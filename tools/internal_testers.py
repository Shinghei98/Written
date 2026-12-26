"""Automatically route internal pilot imports on one Mac, with separate per-owner workers."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from uuid import UUID

import personality_worker as worker
import origin_art_worker
import sticker_worker
from personality_worker import check
from written_ontology.v1 import cards
from prepare_internal_recall import _bytes, _grant, IMPORT_SCHEMA, SUPPORTED

# The storage owner is assigned from the authenticated request. Do not cast a
# user-supplied path component to UUID. An eligible account alone isn't a pilot
# import. Validate the contents again before starting any reader.
DISCOVER = """
    select j.user_id, o.version::text, private.import_storage_root(j.user_id)
      from private.personality_jobs j
      join private.current_import_objects o on o.owner_id=j.user_id::text
           and o.name=j.user_id::text || '/internal-import.json'
     where o.bucket_id='library-photos' and o.version is not null
       and j.completed_at is null and j.ready_at<=now()
       and j.revision=(select s.input_revision from private.active_personality_input(j.user_id,j.import_id) s)
"""

# Filter the owner roster before consulting Storage or active import metadata.
# A held, expired or superseded route still belongs exclusively to AWS.
DISCOVER_UNROUTED = """
    with mac_jobs as materialized (
        select j.user_id, j.import_id, j.revision, j.completed_at, j.ready_at
          from private.personality_jobs j
         where j.completed_at is null and j.ready_at<=now()
           and not exists (select from private.campus_profile_routes r where r.user_id=j.user_id)
    )
""" + DISCOVER.replace("private.personality_jobs", "mac_jobs")


def private_folder(base, owner):
    if owner == base.owner:
        return base.root  # Preserve existing receipts, answers and credentials.
    parent = base.root/"participants"
    parent.mkdir(mode=0o700, exist_ok=True)
    check(not parent.is_symlink() and not (parent.stat().st_mode & 0o077), "Private folder required")
    folder = parent / sha256(base.project.encode() + owner.bytes).hexdigest()
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            path = Path(tmp)/"participant"
            path.mkdir(mode=0o700)
            worker.ex._save(path/"scope.json", dict(owner_id=str(owner), project=base.project))
            worker.ex._save(path/"owner.key", os.urandom(32))
            try:
                path.rename(folder)
            except OSError:
                if not folder.is_dir():
                    raise
    check(not folder.is_symlink(), "Invalid participant directory")
    return folder


class Tester(worker.Project):
    def __init__(self, base, owner, marker):
        super().__init__(private_folder(base, owner))
        check(self.owner == owner and self.project == base.project, "Tester scope mismatch")
        self.marker = marker
        self.version, root = marker
        self.storage.bind(root)
        self.stop = threading.Event()
        self.invalid_marker = False

    def check_membership(self):
        check(not self.stop.is_set(), "Tester no longer active")
        super().check_membership()

    def validate_marker(self):
        self.check_membership()
        # Discovery may already be stale. Reserve the owner before the GET.
        with self.mac_access():
            marker = json.loads(self.storage.read(worker.ex.IMPORT))
            check(isinstance(marker, dict) and marker.get("schema") == IMPORT_SCHEMA, "Internal import required")
            _grant(self.owner, marker, SUPPORTED)

    def confirm(self, db):
        self.check_membership()
        if self._route_db is None:
            worker.require_mac_owner(db, self.owner)
        row = db.execute("""select version::text,private.import_storage_root(%s)
            from private.current_import_objects
            where bucket_id='library-photos' and name=%s and owner_id=%s
            and private.profile_test_eligible(%s)
            and exists(select from public.source_connections where user_id=%s and source='chatgpt')""",
            (self.owner, f"{self.owner}/{worker.ex.IMPORT}", str(self.owner), self.owner, self.owner)).fetchone()
        check(row == self.marker, "Internal enrollment changed")

    def pending(self, db, *, lock=False):
        self.confirm(db)
        return super().pending(db, lock=lock)

    @contextmanager
    def connection(self, *, write=False):
        self.check_membership()
        with super().connection(write=write) as db:
            if write:
                self.confirm(db)
            yield db
            if write:
                self.confirm(db)


def discover(db):
    result = {}
    query = DISCOVER_UNROUTED if worker.routes_installed(db) else DISCOVER
    for owner, version, root in db.execute(query).fetchall():
        check(isinstance(owner, UUID) and owner.int and version and owner not in result,
              "Invalid internal import")
        result[owner] = (version, root)
    return result


def verify(base):
    # The operator's own profile may have moved while others still use the Mac.
    with worker.database(base.project) as db:
        db.execute("set transaction read only")
        worker.check_selection(db)
        rows = discover(db)
    for owner, marker in rows.items():
        tester = Tester(base, owner, marker)
        tester.validate_marker()
        with tester.connection() as db:
            tester.confirm(db)
    worker.log("Automatic pilot verified", len(rows), "requested jobs")


def run_one(tester):
    try:
        try:
            tester.validate_marker()
        except worker.MacRouteBlocked:
            # A concurrent handoff isn't an invalid marker. A later explicit
            # return to the Mac may use this exact version.
            raise
        except (ValueError, TypeError, worker.NotReady):
            # Only a new object version can fix invalid content. Leave network
            # faults retryable and let other accounts continue immediately.
            tester.invalid_marker = not tester.stop.is_set()
            raise
        worker.watch(tester, stop=tester.stop)
    except Exception as exc:
        worker._failure(exc)
    finally:
        tester.verifier.close()
        tester.storage.close_thread()


class Fleet:
    """Only owners with a current requested job get a watcher."""
    def __init__(self, base):
        self.base, self.running, self.last = base, {}, None
        self.rejected = {}

    def reconcile(self, rows):
        self.rejected = {k:v for k,v in self.rejected.items() if rows.get(k) == v}
        for owner, (tester, thread) in list(self.running.items()):
            if rows.get(owner) != tester.marker:
                tester.stop.set()
            if not thread.is_alive():
                if tester.invalid_marker:
                    self.rejected[owner] = tester.marker
                del self.running[owner]
        for owner, marker in rows.items():
            if owner in self.running or self.rejected.get(owner) == marker:
                continue
            try:
                tester = Tester(self.base, owner, marker)
                thread = threading.Thread(target=run_one, args=(tester,), daemon=True)
                thread.start()
                self.running[owner] = (tester, thread)
            except Exception as exc:
                worker._failure(exc)
        status = len(rows), len(self.running)
        if status != self.last:
            worker.log("Automatic pilot accounts", status[0], "watching new imports", status[1])
            self.last = status

    def serve(self):
        worker.log("Starting automatic pilot", cards.POLICY, worker.swipe_receipts.IMPLEMENTATION[:12])
        with (self.base.root/"testers.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            def connect():
                return worker.database(self.base.project)
            art = origin_art_worker.start(connect, worker.log)
            pet = sticker_worker.start_pet(connect, self.base.project, worker.log)
            try:
                while True:
                    try:
                        with worker.database(self.base.project) as db:
                            db.autocommit = True
                            db.read_only = True
                            db.execute("set statement_timeout = '15s'")
                            worker.check_selection(db)
                            while True:
                                self.reconcile(discover(db))
                                time.sleep(2)
                    except Exception as exc:
                        worker._failure(exc)
                        self.reconcile({})
                        time.sleep(8)
            finally:
                art.set()
                pet.set()
                for tester, _ in self.running.values():
                    tester.stop.set()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_folder", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--watch", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--launch-agent", action="store_true")
    args = parser.parse_args()
    base = worker.Project(args.private_folder)
    if args.launch_agent:
        sys.stdout.buffer.write(worker.launch_agent(base, script_path=__file__))
    elif args.check:
        verify(base)
    else:
        Fleet(base).serve()


if __name__ == "__main__":
    main()
