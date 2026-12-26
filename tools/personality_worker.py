"""Consume a ready private Personality job for one explicitly configured owner on this Mac.

Run from the checkout with PYTHONPATH=semantic/src. The Mac's existing database
login is used for polling and publishing. The signed-in Supabase CLI downloads
only this owner's files. Model processes never receive either credential.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import fcntl
from functools import lru_cache
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import sys
import tempfile
import threading
import time
import traceback
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

import export_internal_recall as ex
import claim_review
import card_delivery
import origin_match
import personality_reply
from source_verification import SourceGuard, Changed as SourcesChanged
import swipe_receipts
import source_files
import sol_workload as workload
from photo_verification import (PENDING_SQL, PHOTO_SCOPE_SQL, CutoffFiles, Verifier, SnapshotReads,
                                bind_files, read_controls, controls_snapshot)
from private_storage import PrivateStorage, StorageFailure, is_manifest_page, manifest_pages
from prepare_internal_recall import PHOTO_VISIBILITY, LEGACY_PHOTO_POLICY, PILOT_PHOTO_POLICY, _bytes, prepare
from publish_personality_result import _publish, verified_proof, verified_receipt
from run_sol_analysis import DIRECT, RequestExhausted
from incremental_sol import Session, StoryPhase
from written_ontology import sol_recall


class NotReady(Exception):
    """Only non-personal, fixed diagnostics are logged."""


class Rebuild(NotReady):
    """Content changed under the same connection version. Preserve the old export privately."""


class MacRouteBlocked(NotReady):
    """An owner is reserved for AWS, changing routes or cannot be verified."""


def check(ok, message):
    if not ok:
        raise NotReady(message)


def log(*args):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *args, flush=True)


def advance_story_phase(project, job, phase):
    """A retry can only advance the same unfinished job. Progress is advisory."""
    try:
        with project.connection(write=True) as db:
            db.execute("""
                update private.personality_jobs set story_phase=%s
                 where user_id=%s and import_id=%s and revision=%s and completed_at is null
                   and story_phase<%s
            """, (int(phase), project.owner, job["import_id"], job["revision"], int(phase)))
    except psycopg.Error as error:
        log("Could not report story phase", phase, type(error).__name__)


def check_selection(db):
    check(db.execute("select private.personality_card_selection()").fetchone() == (card_delivery.SELECTION,),
          "Database and worker card policies differ")


def routes_installed(db):
    """Only an absent table means a pre-routing installation. Never mask a denied lookup."""
    row = db.execute("""
        select r is not null, coalesce(pg_catalog.row_security_active(r), false)
          from (select pg_catalog.to_regclass('private.campus_profile_routes') as r) s
    """).fetchone()
    if row == (False, False):
        return False
    if row != (True, False):
        raise MacRouteBlocked("Cannot verify all campus profile routes")
    return True


def require_mac_owner(db, owner):
    """Pair with the route trigger. Use separate READ COMMITTED statements so
    a route committed just before our lock cannot hide in an older snapshot.
    """
    if getattr(db, "autocommit", False) is True and db.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
        raise MacRouteBlocked("Profile reservation requires a transaction")
    if db.execute("""
        select pg_catalog.pg_try_advisory_xact_lock_shared(
            pg_catalog.hashtextextended(%s::uuid::text, 550))
    """, (owner,)).fetchone() != (True,):
        raise MacRouteBlocked("Profile route change in progress")
    if routes_installed(db) and db.execute("""
        select not exists (select from private.campus_profile_routes where user_id=%s)
    """, (owner,)).fetchone() != (True,):
        raise MacRouteBlocked("Profile reserved for campus processing")


def confirmed_swipes(db, owner, sources):
    """Owner-local confirmations for one investigation. Only send question and strength."""
    rows = db.execute("""
        select f.import_id,f.question_id,f.question,f.favourite,h.provenance
          from private.personality_confirmed_swipes(%s) f
          join private.personality_response_history h
            on (h.user_id,h.import_id,h.question_id)=(%s,f.import_id,f.question_id)
          join private.personality_question_evidence d
            on (d.user_id,d.import_id,d.question_id,d.receipt)=(h.user_id,h.import_id,h.question_id,f.receipt)
         order by f.question_id,f.import_id
    """, (owner, owner)).fetchall()
    return verified_confirmations(rows, owner, sources)


def verified_confirmations(rows, owner, sources):
    """Only verified, in-scope owner responses may reach either reader."""
    confirmed = []
    for batch, qid, question, favourite, trace in rows:
        try:
            swipe_receipts.verify(trace, owner, batch, qid, question)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        cited_sources = {r["source"] for r in trace["records"]} | set(trace.get("dependencies", ()))
        cited_sources.update(s for link in trace["bindings"] for s in link.get("sources", ()))
        if cited_sources <= sources:
            confirmed.append((question, favourite))
    return tuple(confirmed)


def database(project):
    dsn = os.environ.get("WRITTEN_DATABASE_URL")
    if not dsn:
        env = Path.home()/".written"/"env"
        check(env.stat().st_mode & 0o077 == 0, "Worker login must be private")
        dsn, = [shlex.split(line.partition("=")[2])[0] for line in _bytes(env).decode().splitlines()
                if line.startswith("WRITTEN_DATABASE_URL=")]
    config = conninfo_to_dict(dsn)
    host = config.get("host", "")
    check(host == f"db.{project}.supabase.co" or
          host.endswith(".pooler.supabase.com") and config.get("user", "").endswith("." + project),
          "Database and Storage project mismatch")
    return psycopg.connect(dsn, prepare_threshold=None, connect_timeout=12, sslmode="require")


@lru_cache(maxsize=1)
def published_names(project):
    """One immutable public dictionary per worker. No account data or feedback."""
    from written_ontology import public_names
    with database(project) as db:
        db.execute("set transaction isolation level repeatable read, read only")
        rows = db.execute("""
            select distinct t.family, t.promoted_concept_id::text, t.english_label,
                   t.original_label, r.preferred_label, r.concept_kind
              from semantic_private.presumed_terms t
              join ontology.concepts c on c.id = t.promoted_concept_id and c.retired_at is null
              join ontology.concept_revisions r on r.concept_id=c.id and r.status='active'
              join ontology.versions v on v.id=r.ontology_version_id and v.status='published'
             where t.canonical_term_id is null and t.excluded_reason is null
               and t.english_label is not null
        """).fetchall()
        # Classify the identity across its published roles. A primary hub or
        # winning occupation would hide a second career. UNION makes the
        # ancestry walk finite even when two published paths form a cycle.
        identities = db.execute("""
            with recursive active as (
                select r.concept_id,r.ontology_version_id,r.concept_kind,r.preferred_label,c.concept_key
                  from ontology.concept_revisions r
                  join ontology.concepts c on c.id=r.concept_id and c.retired_at is null
                  join ontology.versions v on v.id=r.ontology_version_id and v.status='published'
                 where r.status='active'
            ), terms as (
                select t.id,t.promoted_concept_id,t.family,t.person_subtype from semantic_private.presumed_terms t
                  join active a on a.concept_id=t.promoted_concept_id
                 where t.canonical_term_id is null and t.excluded_reason is null
            ), edges as (
                select e.subject_concept_id as subject,e.object_concept_id as object,e.predicate_key
                  from ontology.concept_edges e
                  join active s on s.concept_id=e.subject_concept_id and s.ontology_version_id=e.ontology_version_id
                  join active o on o.concept_id=e.object_concept_id
                 where e.status='active' and e.predicate_key in ('broader','member_of_group','performed_by','composed_by')
            ), anchors(id,music) as (
                select concept_id,concept_key='hub:music' from active where concept_kind='hub'
                union select object,true from edges where predicate_key='composed_by'
                union select promoted_concept_id,true from terms
                       where family in ('album','music_work','music_recording') or person_subtype='composer'
                union select t.promoted_concept_id,true from terms t
                       join semantic_private.person_category_support s on s.term_id=t.id
                       where s.category='composer' and s.support>0
            ), links(child,parent) as (
                select subject,object from edges where predicate_key in ('broader','member_of_group')
                union select object,subject from edges where predicate_key='performed_by'
            ), ancestry(id,music) as (
                select id,music from anchors
                union select l.child,a.music from ancestry a join links l on l.parent=a.id
            ), roles as (
                select id,bool_or(music) as music from ancestry group by id
            )
            select coalesce(t.family,'creator'),a.concept_id::text,r.music,
                   array_prepend(a.preferred_label,array(
                      select l.label from ontology.concept_labels l
                       where l.concept_id=a.concept_id and l.ontology_version_id=a.ontology_version_id
                         and l.status='active'))
              from active a left join roles r on r.id=a.concept_id
              left join (select distinct promoted_concept_id,family from terms where family in ('person','group')) t
                on t.promoted_concept_id=a.concept_id
             where a.concept_kind='creator'
        """).fetchall()
    return public_names.Catalogue.published(rows, identities=identities)


class MacVerifier(Verifier):
    """The transfer verifier uses its own socket, including for standalone benchmarks."""
    def __init__(self, project):
        super().__init__(project.owner, lambda: database(project.project), project.storage)
        self.project = project

    def read(self, *, job=None):
        with self.project.mac_access():
            self.project.check_membership()
            return super().read(job=job)


class Project:
    @property
    def name_directory(self):
        return published_names(self.project)

    def check_membership(self):
        # SourceGuard invokes this even inside a cached send window. Never
        # transparently replace a lost transaction in the middle of a job.
        if self._route_db is not None:
            self._route_db.execute("select 1")

    def __init__(self, root: Path):
        self.root = root.resolve()
        check(self.root.stat().st_mode & 0o077 == 0, "Use a private worker folder")
        scope = json.loads(_bytes(self.root/"scope.json"))
        self.owner = UUID(scope["owner_id"])
        self.project = scope["project"]
        check(self.owner.int and re.fullmatch("[a-z0-9]{20}", self.project), "Invalid project binding")
        self._connection_lock = threading.Lock()
        self._idle = None
        self.exhausted = set()
        self.paused_job = None
        self.storage = PrivateStorage(self.project, self.owner)
        self._route_db = None
        self.verifier = MacVerifier(self)
        self.key = self.root/"owner.key"
        check(self.key.stat().st_mode & 0o077 == 0 and len(_bytes(self.key)) >= 32, "Missing private key")
        # Isolate old response, OCR, and JPEG caches even for identical requests.
        scope = self.owner.bytes + self.project.encode() + PHOTO_VISIBILITY.encode()
        self.cache_secret = hmac.digest(_bytes(self.key), scope, "sha256")
        self.cache_root = self.root / ("incremental-" + sha256(self.cache_secret).hexdigest()[:24])
        self.cache_root.mkdir(mode=0o700, exist_ok=True)
        check(not self.cache_root.is_symlink() and not self.cache_root.stat().st_mode & 0o077,
              "Private cache required")

    def session(self):
        def prior(sources):
            with self.connection() as db:
                return confirmed_swipes(db, self.owner, sources)
        return Session(self.cache_root, self.cache_secret, ontology=DIRECT,
                       exhausted=getattr(self, "exhausted", None), confirmed_swipes=prior)

    @contextmanager
    def reuse_connections(self):
        """Keep at most two idle sockets for this owner and this watcher only."""
        with self._connection_lock:
            check(self._idle is None, "Watcher already using this project")
            sockets = self._idle = []
        try:
            yield
        finally:
            with self._connection_lock:
                self._idle = None
            for _, db in sockets:
                db.close()

    def _expire_connections(self):
        cutoff = time.monotonic() - 60
        while self._idle and self._idle[0][0] < cutoff:
            self._idle.pop(0)[1].close()

    @contextmanager
    def borrow_connection(self):
        # Never wait on a long read or lend a socket to simultaneous transactions.
        with self._connection_lock:
            self._expire_connections()
            sockets = self._idle
            db = sockets.pop()[1] if sockets else None
        if db is None or db.closed:
            db = database(self.project)
        try:
            yield db
        except BaseException:
            db.close()
            raise
        with self._connection_lock:
            if (sockets is self._idle and sockets is not None and len(sockets) < 2
                    and not db.closed and not db.autocommit
                    and db.info.transaction_status == psycopg.pq.TransactionStatus.IDLE):
                sockets.append((time.monotonic(), db))
            else:
                db.close()

    @contextmanager
    def mac_access(self):
        """Hold this owner's route stable across a read or an entire job.

        Use a separate READ COMMITTED transaction so the main repeatable-read
        snapshot starts *after* admission. Transaction pooling is supported.
        No connection, source or job rows remain locked during model calls.
        """
        if self._route_db is not None:
            if self._route_db.closed:
                raise MacRouteBlocked("Lost Mac profile reservation")
            yield self._route_db
            return
        with self.borrow_connection() as db, db.transaction():
            db.execute("set transaction isolation level read committed, read only")
            require_mac_owner(db, self.owner)
            yield db

    @contextmanager
    def mac_job(self):
        """One dedicated reservation shared by the current job's reader threads."""
        check(self._route_db is None, "Profile already running")
        with self.mac_access() as db:
            self._route_db = db
            try:
                yield
            finally:
                self._route_db = None

    @contextmanager
    def connection(self, *, write=False, rollback=False):
        with ExitStack() as stack:
            if not write:
                stack.enter_context(self.mac_access())
            db = stack.enter_context(self.borrow_connection())
            stack.enter_context(db.transaction(force_rollback=rollback))
            with db.pipeline():
                if not write:
                    db.execute("set transaction isolation level repeatable read, read only")
                else:
                    db.execute("set transaction isolation level read committed")
                db.execute("set local time zone 'UTC'")
                db.execute("set local lock_timeout = '5s'")
                if write:
                    # Empty projections and claim reports have no card receipt.
                    # Scope this version to the transaction, including pooled connections.
                    db.execute("select set_config('written.card_selection', %s, true)", (card_delivery.SELECTION,))
            if write:
                # Reacquire on the actual commit socket for progress, receipts
                # and deck publication even if the outer connection is lost.
                require_mac_owner(db, self.owner)
            self.check_membership()
            yield db

    def pending(self, db, *, lock=False):
        # Match the RPC's lock order. Release row locks before downloads or model calls.
        if self._route_db is None:
            require_mac_owner(db, self.owner)
        if lock:
            db.execute("""select source from public.source_connections
                          where user_id=%s and source<>'user' order by source for update""",
                       (self.owner,)).fetchall()
        row = db.execute(PENDING_SQL + (" for update" if lock else ""), (self.owner,)).fetchone()
        return dict(import_id=row[0], revision=row[1]) if row else None

    def check_transfer(self, job, files):
        latest = self.verifier.read(job=job)
        return files if files == latest else latest

    def _inventory(self, db, sql, params, *, photos=False):
        # Bind the download folder in the same snapshot as the object versions.
        with db.pipeline():
            scope = db.execute(PHOTO_SCOPE_SQL if photos else "select private.import_storage_root(%s)",
                               (self.owner,))
            rows = db.execute(sql, params)
        files = {name: [version, size] for name, version, size in rows}
        if photos:
            return bind_files(self.storage, scope.fetchone(), files)
        self.storage.bind(scope.fetchone()[0])
        return files

    def files(self, db):
        return self._inventory(db, """
            select split_part(name, '/', 2), version, (metadata->>'size')::bigint
            from private.current_import_objects where bucket_id='library-photos'
            and name like %s and name ~ '^[^/]+/[^/]+$'
        """, (str(self.owner) + "/%",), photos=True)

    def control_files(self, db):
        """Read just this owner's consent and import versions for a source check."""
        return self._inventory(db, """
            select split_part(name, '/', 2), version, (metadata->>'size')::bigint
            from private.current_import_objects where bucket_id='library-photos'
            and name in (%s, %s)
        """, (f"{self.owner}/{ex.IMPORT}", f"{self.owner}/{ex.DECISION}"))

    def download(self, dest, name):
        start = workload._ms()
        try:
            with self.mac_access():
                ex._save(dest, self.storage.read(name))
        finally:
            if workload.ENABLED:
                workload.event(self, "download", start=start, item=workload._tag(name),
                               photo=name.endswith(".jpg"))


class Live(ex.Supabase):
    """Reuse the same ownership, withdrawal, source and evidence checks as manual exports."""
    def __init__(self, project, db, inventory, objects):
        self.project, self.db, self.inventory = project, db, inventory
        self.photo_cutoff = isinstance(inventory, CutoffFiles)
        self.local = {p.name:p for p in objects.rglob("*") if p.is_file()}

    def query(self, sql, *params):
        return [r[0] for r in self.db.execute(sql, params)]

    def storage(self, owner, name):
        check(owner == self.project.owner and name in self.inventory, "Storage object unavailable")
        raw = _bytes(self.local[name])
        check(len(raw) == self.inventory[name][1], "Storage size mismatch")
        if name == source_files.MANIFEST:
            if self.photo_cutoff:
                check(raw == self.inventory.manifest, "Frozen photo manifest changed")
                return raw
            from private_storage import expand_manifest
            return expand_manifest(raw, lambda page: self.storage(owner, page))
        return raw

    def ready(self):
        owner = self.project.owner
        raw, links, routes, _ = ex._state(self, owner, None, private_sol=True)
        check(json.loads(raw)["schema"] == ex.IMPORT_SCHEMA and routes.get("chatgpt", {}).get("route") == "model",
              "A current authorized Personality submission is required")
        for link in links:
            if link["source"] == "photos":
                check(source_files.MANIFEST in self.inventory, "Waiting for photo manifest")
                manifest = source_files._manifest(self, owner)
                count = manifest.get("count")
                selection = manifest.get("selection")
                check(type(count) is int and count == len(manifest["photos"])
                      and (selection == PILOT_PHOTO_POLICY or (selection == LEGACY_PHOTO_POLICY and count <= 500)),
                      "Waiting for the current pilot photo inventory")
                # Place lookups may retry independently after the final upload.
                check(not manifest.get("photos_still_to_upload"), "Waiting for photo uploads")
                names = {photo["file"] for photo in manifest["photos"]}
                check(names == source_files._images(self, owner).keys() and (not names or names <= self.image_names(owner)),
                      "Waiting for all image uploads")
            elif link["source"] == "twitter":
                check(self.current_x_pages(owner) or not link["record_count"], "X upload incomplete")
        return {c["source"] for c in links}


class VerifiedLive(SnapshotReads, Live):
    """Reuse control reads only within a single repeatable-read transaction."""
    def __init__(self, project, db, inventory, objects):
        super().__init__(project, db, inventory, objects)
        with db.pipeline():
            controls = read_controls(db,project.owner)
        self._metadata = controls_snapshot(project.owner, inventory, controls)

    @property
    def metadata(self):
        return self._metadata

    def records(self, owner, source, kinds):
        self._scope(owner)
        if hasattr(self, "_batch_rows"):
            return Live.records(self,owner,source,kinds)
        return super().records(owner,source,kinds)

    def current_x_pages(self, owner):
        self._scope(owner)
        if not hasattr(self, "_pages"):
            self._pages = super().current_x_pages(owner)
        return self._pages


class _SampleGuard(SourceGuard):
    """Keep the sample's owner reservation until the caller releases the guard."""
    def __init__(self, project, *, since):
        super().__init__(project, lambda: database(project.project), since=since)
        self.reservation = ExitStack()
        self.reservation.enter_context(project.mac_job())

    def close(self):
        try:
            super().close()
        finally:
            self.reservation.close()


def verify_sample(project, folder, *, sources, images, since, timings=None):
    """Pin a saved private sample without creating, completing or publishing a job.

    The sample's photo scope is the exact set of versioned visible originals in
    its receipt. No photo summaries or unrelated JPEGs are part of this export.
    Caller closes the returned guard after a forced check at local release.
    """
    class Sample(VerifiedLive):
        def records(self, owner, source, kinds):
            self._scope(owner)
            return [] if source == "photos" else super().records(owner,source,kinds)

    guard = _SampleGuard(project, since=since)
    start = time.monotonic()
    try:
        db = guard.connection()
        connected = time.monotonic()
        with db.transaction():
            db.execute("set transaction isolation level repeatable read, read only")
            view = source_files._view(project, Sample, db, photos=images)
            inventory = time.monotonic()
            if "photos" in sources:
                receipt = json.loads(_bytes(folder/"photo-receipt.json"))
                check(images.keys() == receipt["files"].keys() and
                      images.items() <= source_files._images(view,project.owner).items(),
                      "Sample photo scope changed")
                for name,digest in receipt["files"].items():
                    check(sha256(_bytes(folder/"photos"/name)).hexdigest() == digest,
                          "Sample image changed")
            else:
                check(not images, "Unexpected sample photos")
            visible = time.monotonic()
            guard.bind(db,view,folder,sources=sources,image_only=True)
            saved = json.loads(_bytes(folder/"snapshot.json"))
            check(all(source_files._permitted(c) for c in saved["connections"]), "Inactive sample source")
        if timings is not None:
            timings.update(connect=connected-start, inventory=inventory-connected,
                           visible_images=visible-inventory, authorization_and_comparison=time.monotonic()-visible)
        return guard
    except BaseException:
        guard.close()
        raise


def job_folder(root, job):
    return source_files.job_folder(root, job)


def _refresh_files(project, job, objects, files, latest, *, staging=False):
    """Prove refreshed controls equivalent before accepting their Storage versions."""
    if files == latest:
        return latest
    changed = {name for name in files.keys() | latest.keys() if files.get(name) != latest.get(name)}
    if source_files.MANIFEST in changed and isinstance(latest, CutoffFiles):
        raise Rebuild("Frozen photo manifest changed")
    if any(map(is_manifest_page, changed)):
        # An incoming index is published last. Until then its pages do not
        # belong to this job. Every page in the current index remains pinned.
        pinned = set(manifest_pages(_bytes(objects/source_files.MANIFEST))) if source_files.MANIFEST in files else set()
        changed = {n for n in changed if n in pinned or not is_manifest_page(n)}
        if not changed:
            return latest
    if not changed <= {ex.IMPORT, source_files.MANIFEST} or not changed <= (files.keys() & latest.keys()):
        raise Rebuild("Private inventory changed")
    with tempfile.TemporaryDirectory(dir=objects.parent) as scratch:
        for name in changed:
            check(latest[name][0] and latest[name][0] != files[name][0], "Invalid control version")
            target = Path(scratch)/name
            project.download(target, name)
            raw = _bytes(target)
            check(len(raw) == latest[name][1], "Control size mismatch")
            original, = objects.rglob(name)
            before, after = _bytes(original), raw
            if before != after and not (name == source_files.MANIFEST and ex.same_manifest(before, after)):
                raise Rebuild("Import contents changed")
        # A GET is by name. Bind its bytes to the version we just compared.
        check(project.check_transfer(job, latest) == latest, "Controls changed during refresh")
        if staging:
            for name in changed:
                (Path(scratch)/name).replace(objects/name)
    return latest


@contextmanager
def _stable_inputs(project, job, objects, files, *, staging=False, write=False):
    """Only hand off a matching snapshot. Never download while holding publication locks."""
    for _ in range(3):
        with project.connection(write=write) as db:
            check(project.pending(db, lock=write) == job, "Job was superseded")
            latest = project.files(db)
            if latest == files:
                yield db, files
                return
        files = _refresh_files(project, job, objects, files, latest, staging=staging)
    raise NotReady("Inputs changed repeatedly during verification")


def objects_for(project, folder, job, files):
    """Return the local byte inventory and the verified current Storage inventory."""
    objects = folder/"objects"
    anchor = folder/"anchor.json"
    if anchor.exists():
        saved = json.loads(_bytes(anchor))
        check(saved["job"] == job, "Different import")
        # The original export and photo receipt pin the exact manifest bytes,
        # whose size may differ from a verified timestamp-only rewrite.
        latest = _refresh_files(project, job, objects, saved["files"], files)
        return (latest if isinstance(latest, CutoffFiles) else saved["files"]), latest
    # Never expose a partial transfer as a ready folder, even after interruption.
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        fresh = Path(scratch)/"objects"
        fresh.mkdir(mode=0o700)
        previous = project.root/"latest.json"
        # Read only the current control documents and explicitly listed images.
        controls = {ex.IMPORT, ex.DECISION, source_files.MANIFEST} & files.keys()
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda name: source_files.read_control(project, files, fresh/name, name),
                          sorted(controls)))
        if source_files.MANIFEST in controls and not isinstance(files, CutoffFiles):
            pages = source_files._manifest_controls(project, files, _bytes(fresh/source_files.MANIFEST))
            for name, path in pages.items():
                os.link(path, fresh/name)

        def recheck():
            nonlocal files
            latest = project.check_transfer(job, files)
            files = _refresh_files(project, job, fresh, files, latest, staging=True)

        with _stable_inputs(project, job, fresh, files, staging=True) as (db, files):
            view = Live(project, db, files, fresh)
            images = source_files._images(view, project.owner) if "photos" in view.ready() else {}
            manifest = source_files._manifest(view, project.owner)["photos"] if images else []
        checksums = {}
        if images:
            check(len(images) == len(manifest), "Missing versioned images")
            checksums = {r["file"]: r["sha256"] for r in manifest if "sha256" in r}
        remaining = set(images)
        for name, path in source_files.reusable_photos(project, images, checksums=checksums):
            os.link(path, fresh/name)
            remaining.remove(name)
        if previous.exists():
            old = job_folder(project.root, json.loads(_bytes(previous)))
            receipt = old/"export"/"photo-receipt.json"
            if (old/"anchor.json").exists() and receipt.exists():
                proof = json.loads(_bytes(receipt))
                ex._owner(proof,project.owner)
                versions = json.loads(_bytes(old/"anchor.json"))["files"]
                for path in (old/"objects").rglob("*.jpg"):
                    if (path.name in remaining and ex._photo_name(path.name)
                            and files[path.name][0] and versions.get(path.name) == files[path.name]
                            and not path.is_symlink() and path.is_file()
                            and checksums.get(path.name,proof["files"].get(path.name)) == proof["files"].get(path.name)
                            and proof["files"].get(path.name)==sha256(_bytes(path)).hexdigest()):
                        os.link(path, fresh/path.name)
                        checksums[path.name] = proof["files"][path.name]
                        remaining.remove(path.name)
        if remaining:
            batch = {r["file"]:images[r["file"]] for r in manifest if r["file"] in remaining}
            fetched = source_files.fetch_photos(project, batch, recheck=recheck, checksums=checksums)
            check(fetched.keys() == remaining, "Incomplete photo download")
            for name, path in fetched.items():
                os.link(path, fresh/name)
        if objects.exists():
            objects.rename(Path(scratch)/"interrupted")
        fresh.rename(objects)
        tmp = Path(scratch)/"anchor.json"
        ex._save(tmp, dict(job=job, files=files))
        tmp.rename(anchor)
    return files, files


def current(project, folder, job, *, export=False, verification=None):
    with project.connection() as db:
        check(project.pending(db) == job, "Job was superseded")
        files = project.files(db)
    local, files = objects_for(project, folder, job, files)
    with _stable_inputs(project, job, folder/"objects", files) as (db, files):
        view = VerifiedLive if verification is not None else Live
        snap = view(project, db, local, folder/"objects")
        sources = snap.ready()
        dest = folder/"export"
        if verification is not None:
            verification.bind(db, snap, dest, create=export and not dest.exists())
            verification.files = files
        elif export and not dest.exists():
            ex.run(snap, owner_id=project.owner, output=dest)
        else:
            ex.run(snap, owner_id=project.owner, recheck=dest)
    return sources, files


def prepare_job(project, folder, job, *, verification=None):
    sources, _ = current(project, folder, job, export=True, verification=verification)
    dest, run = folder/"export", folder/"run"
    if run.exists():
        try:
            personality_reply.check_prepared(json.loads(_bytes(run/"evidence.json")))
        except personality_reply.PromptOnly:
            raise
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise Rebuild("Superseded or invalid prepared evidence") from exc
    else:
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staging = Path(tmp)/"run"
            prepare(owner_id=str(project.owner), snapshot=dest/"snapshot.json",
                    consent=dest/"consent.json", key=project.key, output=staging,
                    incremental=True, ocr_cache=project.cache_root/"ocr")
            staging.rename(run)
    try:
        proof = verified_proof(run, project.owner, project.key)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise Rebuild("Superseded or invalid source proof") from exc
    # Alternate Personality providers share the "chatgpt" connection slot.
    expected = sorted(proof.get("personality_provider", "chatgpt") if source == "chatgpt" else source
                      for source in sources)
    check(proof.get("chatgpt_import_id") == job["import_id"] and proof["sources"] == expected,
          "Run does not cover the current import")
    check(not proof.get("image_review",{}).get("missing"), "Missing uploaded images")
    log("Ready", len(sources), "sources", sum(proof["cards_by_source"].values()), "items")
    if "screening" in proof:
        plan = proof["screening"]
        log("Screening",plan["retained"],"retained",len(plan["skipped"]),"empty",
            len(plan["mirrors"]),"mirrors",len(plan["aliases"])+proof["projected_duplicate_count"],"duplicates")
    return run


def _replace_questions(db, owner, import_id, revision, cards, digest, review):
    """Write the sealed deck, evidence and private claims in the job transaction."""
    profile, index, withheld = review
    card_delivery.validate(cards)
    delivery = [swipe_receipts.bind(card, owner, import_id, revision, digest) for card in cards]
    accepted, = db.execute("""
        select private.replace_personality_questions(%s, %s, %s, %s, %s)
    """, (owner, import_id, revision, Jsonb(delivery), digest)).fetchone()
    if accepted is not True:
        return False
    card_delivery.remember_public_names(db, owner, delivery)
    evidence = claim_review.question_evidence(cards, delivery, index)
    saved, = db.execute("""
        select private.publish_personality_question_evidence(%s,%s,%s)
    """, (owner, import_id, Jsonb(evidence))).fetchone()
    check(saved is True, "Card evidence changed during publication")
    saved, = db.execute("""
        select private.publish_personality_claims(%s,%s,%s,%s,%s,%s::text[])
    """, (owner, import_id, revision, digest, Jsonb(profile), withheld)).fetchone()
    check(saved is True, "Claims changed during publication")
    return True


def focused_deck(folder, digest, guard, *, owner=None, directory=None):
    """Derive the questions from this exact receipt without changing the blind inventory."""
    from refresh_personality_deck import prior_exclusions
    raw = _bytes(folder/"sealed"/"predictions.json")
    check(sha256(raw).hexdigest() == digest, "Report mismatch")
    data = json.loads(raw)
    try:
        sol_recall.require_direct_report(data)
    except (ValueError, KeyError, TypeError) as exc:
        raise NotReady("A live seal requires a verified global investigation") from exc
    excluded = prior_exclusions(folder, digest)
    # The final worker revalidates inside the locked publication transaction.
    # Only the private intermediate receipt can use a local check.
    local = guard.local if isinstance(guard,SourceGuard) else None
    cards, view = card_delivery.sealed(raw, digest, folder/"live-card-cache", guard, excluded,
                                       owner=owner, before_local_record=local,
                                       directory=directory)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp)/"reviewed-deck.json"
        ex._save(path, view)
        path.replace(folder/path.name)
    return cards, claim_review.inventory(data, digest, excluded, review=view)


def finish(project, folder, job, *, verification=None):
    """Seal locally first. Publish the receipt and acknowledge the job in one transaction."""
    sealed = folder/"sealed"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        dest = Path(tmp)/"sealed"
        owner, proof, digest = verified_receipt(run=folder/"run", output=dest, owner_id=project.owner,
                                                 key=project.key)
        check(owner == project.owner and proof.get("review_mode") == DIRECT
              and proof["chatgpt_import_id"] == job["import_id"], "Stale result")
        if sealed.exists():
            check(sha256(_bytes(sealed/"predictions.json")).hexdigest() == digest, "Report mismatch")
        else:
            dest.rename(sealed)
    if verification is None:
        current(project, folder, job)

    guard = verification or send_guard(project, job)
    with workload.selection(project, "sealed"):
        cards, review = focused_deck(folder, digest, guard,
                                     owner=owner,
                                     directory=getattr(project, "name_directory", None))
    # This is the same filtered inventory used for the exact review. Never
    # consult previous imports, the general investigator's guesses or swipes.
    origin = origin_match.agreed_city(review[1].values(), guard) if review else None
    if verification is None:
        _, files = current(project, folder, job)
    else:
        files = verification.files
    workload.event(project, "seal_start")
    with _stable_inputs(project, job, folder/"objects", files, write=True) as (db, _):
        if verification is not None:
            verification(publication=db)
        _publish(db, owner, proof, digest)
        done = db.execute("""
            update private.personality_jobs set completed_at=clock_timestamp()
            where user_id=%s and import_id=%s and revision=%s and completed_at is null
              and revision=private.personality_revision(user_id)
        """, (owner, job["import_id"], job["revision"]))
        check(done.rowcount == 1, "Job changed before completion")
        check(_replace_questions(db, owner, job["import_id"], job["revision"], cards, digest, review),
              "Question queue changed before completion")
        if origin:
            # Replacing a review recreates this private header. An abstention
            # therefore clears the previous choice, even for the same digest.
            saved = db.execute("""
                update private.personality_claim_reports set origin_city=%s, origin_country=%s
                where user_id=%s and import_id=%s and revision=%s and prediction_sha256=%s
            """, (origin.city, origin.country, owner, job["import_id"], job["revision"], digest))
            check(saved.rowcount == 1, "Origin review changed before completion")
    workload.delivered(project, "seal_committed", job["import_id"], cards)
    with tempfile.TemporaryDirectory(dir=project.root) as tmp:
        latest = Path(tmp)/"latest.json"
        ex._save(latest,job)
        latest.replace(project.root/"latest.json")
    log("Completed matching report and receipt")


def check_membership(project):
    # Standalone simulations supply a minimal project without a live roster.
    if hasattr(project, "check_membership"):
        project.check_membership()


def send_guard(project, job):
    """Recheck one live version per concurrent reader group, including retries."""
    lock = threading.Lock()
    valid_until = 0.0
    stopped = False

    def verify():
        nonlocal valid_until, stopped
        with lock:
            check_membership(project)
            check(not stopped, "Stopped sending changed inputs")
            if time.monotonic() < valid_until:
                return
            stopped = True
            with project.connection() as db:
                check(project.pending(db) == job, "Job changed during analysis")
            valid_until = time.monotonic() + 10
            stopped = False
    return verify


@contextmanager
def _owner_lock(project):
    # Both a fleet watcher and a manually launched worker use this owner directory.
    with (project.root/"worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def drain(project, *, check_only=False):
    """Start a reader only after verifying a complete, requested all-source export."""
    with _owner_lock(project), ExitStack() as lifetime:
        lifetime.enter_context(project.mac_job())
        with project.connection() as db:
            job = project.pending(db)
            if job and not check_only:
                check_selection(db)
                if job == project.paused_job:
                    return
                if project.paused_job:
                    project.paused_job = None
                    project.exhausted.clear()
        if not job:
            if check_only:
                log("No ready job")
            return
        folder = job_folder(project.root, job)
        if check_only:
            check((folder/"anchor.json").is_file(), "Job has not been prepared yet")
            current(project, folder, job)
            log("Current job and export matched")
            return
        folder.mkdir(mode=0o700, exist_ok=True)
        workload.event(project, "job_started", batch=workload.phone_key(job["import_id"]),
                       reader_version=DIRECT, policy=card_delivery.SELECTION,
                       implementation=swipe_receipts.IMPLEMENTATION)
        try:
            started = time.monotonic()
            verification = SourceGuard(project, lambda: database(project.project), job=job)
            lifetime.callback(verification.close)
            advance_story_phase(project, job, StoryPhase.READING)
            run = prepare_job(project, folder, job, verification=verification)
            prepared = time.monotonic()
            workload.event(project, "job_prepared")
            if (run/"screen"/"verified.json").exists():
                try:
                    sol_recall.check_verification(run)
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    raise Rebuild("Invalid or outdated verification marker") from exc
                advance_story_phase(project, job, StoryPhase.CONSOLIDATING)
            else:
                from run_sol_analysis import analyze
                # Slow downloads or OCR may have outlived the original snapshot.
                verification(force=True)
                session = project.session()
                session.report_story_phase = lambda phase: advance_story_phase(project, job, phase)
                analyze(run, before_send=verification, incremental=session, ontology=DIRECT)
            analyzed = time.monotonic()
            workload.event(project, "job_analyzed")
            finish(project, folder, job, verification=verification)
            workload.event(project, "job_completed")
            log("Final job seconds", "prepare",round(prepared-started,2),
                "analysis",round(analyzed-prepared,2),"publish",round(time.monotonic()-analyzed,2))
            source_files.discard_photos(project)
        except RequestExhausted:
            project.paused_job = job
            raise
        except personality_reply.PromptOnly as exc:
            project.paused_job = job
            raise NotReady(str(exc)) from exc
        except (Rebuild, SourcesChanged):
            folder.rename(project.root / f"superseded-{time.time_ns()}")
            raise


def _failure(exc):
    # Never print database diagnostics, evidence or model responses.
    frames = [(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-4:]]
    safe = isinstance(exc, (NotReady, StorageFailure, source_files.PhotoDownloadError, RequestExhausted))
    reason = str(exc) if safe else ""
    log("Unfinished", type(exc).__name__, reason, frames)


def watch(project, *, stop=None):
    """Poll only requested jobs. Keep all model work behind drain's input checks."""
    stop = stop or threading.Event()
    delay = 15
    with project.reuse_connections(), ExitStack() as lifetime:
        lifetime.callback(project.verifier.close)
        while not stop.is_set():
            try:
                drain(project)
                delay = 15
                stop.wait(15 if project.paused_job else 2)
            except (BlockingIOError, NotReady) as exc:
                if isinstance(exc, NotReady):
                    _failure(exc)
                stop.wait(15)
            except Exception as exc:
                _failure(exc)
                stop.wait(delay)
                delay = min(900, delay * 2)
            finally:
                # A long-lived owner watcher may pick up a new import on the next poll.
                project.storage.release()


def launch_agent(project, *, script_path=None):
    """Generate an owner-local user agent. No token, user ID or database URL in the plist."""
    script = Path(script_path or __file__).resolve()
    repo = script.parents[1]
    paths = []
    for name in ("supabase", "codex"):
        binary = shutil.which(name)
        check(binary and Path(binary).is_absolute(), "Missing CLI")
        paths.append(str(Path(binary).parent))
    config = dict(Label="com.written.private-sol",
                  ProgramArguments=[sys.executable, "-u", str(script), str(project.root), "--watch"],
                  WorkingDirectory=str(repo), RunAtLoad=True, KeepAlive=True, ThrottleInterval=60,
                  EnvironmentVariables=dict(PYTHONPATH=str(repo/"semantic"/"src"), LANG="en_US.UTF-8",
                                            PATH=":".join(paths + ["/opt/homebrew/bin","/usr/bin","/bin","/usr/sbin"])),
                  StandardOutPath=str(project.root/"worker.log"),
                  StandardErrorPath=str(project.root/"worker.err"),
                  Umask=0o077)
    return plistlib.dumps(config)


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("private_folder",type=Path)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Verify a prepared export without inference or publication")
    modes.add_argument("--watch", action="store_true", help="Process future ready jobs for this account")
    modes.add_argument("--launch-agent", action="store_true", help="Print a macOS user agent plist")
    args = p.parse_args()
    try:
        project = Project(args.private_folder)
        if args.launch_agent:
            sys.stdout.buffer.write(launch_agent(project))
        elif args.watch:
            import origin_art_worker
            import sticker_worker
            def connect():
                return database(project.project)
            art = origin_art_worker.start(connect, log)
            pet = sticker_worker.start_pet(connect, project.project, log)
            try:
                watch(project)
            finally:
                art.set()
                pet.set()
        else:
            drain(project, check_only=args.check)
    except BlockingIOError:
        return  # The previous wakeup is still running.
    except Exception as exc:
        _failure(exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
