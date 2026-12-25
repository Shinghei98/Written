"""Short read-only snapshots for the private downloader. Never open a model session."""
from dataclasses import dataclass, field
from hashlib import sha256
from threading import Lock
from time import monotonic

from psycopg.types.json import Jsonb

import export_internal_recall as ex
from written_ontology.sol_pipeline import _json


# Read the folder, the current job's photo subset and object versions in
# the same snapshot. A null cutoff is an import made before this protocol.
PHOTO_SCOPE_SQL = """
    select private.import_storage_root(a.id), c.manifest, c.versions,
           j.user_id is not null and not exists (
               select from public.source_connections s where s.user_id=a.id and s.source='photos'
           ) as without_photos
      from (values (%s::uuid)) a(id)
      left join private.personality_jobs j on j.user_id=a.id
      left join private.personality_photo_cutoffs c using(user_id, import_id)
"""


def _controls(files):
    return {k:v for k,v in files.items() if k in {ex.IMPORT, ex.DECISION}}


class CutoffFiles(dict):
    """An ordinary version inventory with a database-backed manifest."""

    def __init__(self, files, manifest, versions):
        super().__init__(_controls(files))
        rows = ex.visible_photos(manifest, internal=True)
        if (len(rows) != len(versions) or len(rows) != len(manifest["photos"])
                or {r["file"] for r in rows} != versions.keys()):
            raise ex.Refused("Inconsistent photo cutoff.")
        for name, version in versions.items():
            if not ex._photo_name(name) or not version or name not in files or files[name][0] != version:
                raise ex.Refused("A selected photo changed.")
            self[name] = files[name]
        self.manifest = _json(manifest).encode()
        self.photo_count = len(rows)
        self["manifest.json"] = [sha256(self.manifest).hexdigest(), len(self.manifest)]


def bind_files(storage, scope, files):
    root, manifest, versions, without_photos = scope
    storage.bind(root)
    if without_photos:
        return _controls(files)
    if manifest is None and versions is None:
        return files
    return CutoffFiles(files, manifest, versions)


PENDING_SQL = """
    select import_id::text, revision
    from private.personality_jobs
    where user_id=%s and ready_at<=now() and completed_at is null
      and revision=(select s.input_revision from private.active_personality_input(user_id,import_id) s)
"""

# Keep the full eligibility/withdrawal metadata, without fetching the report text.
REPORT_STATE_SQL = """
    select to_jsonb(d) - 'detail' - 'removed_reason'
    from public.summary_distilled_records d
    where d.user_id=%s and d.source='chatgpt' and d.data_type='personality_v4'
      and d.item_id='current' and d.removed_at is null
      and exists (select from private.current_import_objects o where o.bucket_id='library-photos'
                  and o.name=d.user_id::text || '/recall-consent.json')
"""

# Compare the complete inventory on the server. A version change, addition or
# deletion affects only its prefix. FULL JOIN also reports vanished prefixes.
INVENTORY_SQL = """
    with items as (
      select split_part(name,'/',2) filename, version, (metadata->>'size')::bigint bytes
      from private.current_import_objects where bucket_id='library-photos'
        and name like %s and name ~ '^[^/]+/[^/]+$'
    ), buckets as (
      select case when filename ~ '^[0-9a-f]{32}[.]jpg$' then left(filename,2)
                  when filename ~ '^manifest-[0-9a-f]{64}[.]json$' then 'm-' || substr(filename,10,2)
                  else '-' end part,
             jsonb_object_agg(filename,jsonb_build_array(version,bytes)) payload
      from items group by 1
    ), current_versions as (
      select part, encode(sha256(convert_to(payload::text,'UTF8')),'hex') signature, payload
      from buckets
    )
    select coalesce(part,key), signature, payload
    from current_versions full join jsonb_each_text(%s::jsonb) on part=key
    where signature is distinct from value
"""


@dataclass
class Snapshot:
    owner: object
    files: dict
    eligible: bool
    links: list
    presets: list
    reports: list
    controls: dict = field(default_factory=dict)


class SnapshotReads:
    """Serve only the metadata reads used by the shared source validation code."""
    @property
    def metadata(self):
        return self.db

    def _scope(self, owner):
        if self.metadata.owner != owner:
            raise ex.Refused("Unexpected verification owner.")

    def collaborator(self, owner):
        self._scope(owner)
        return self.metadata.eligible

    def has_choice(self, owner):
        self._scope(owner)
        return ex.DECISION in self.inventory

    def _preset_rows(self, owner):
        self._scope(owner)
        return self.metadata.presets

    def connections(self, owner, selected):
        self._scope(owner)
        return [c for c in self.metadata.links if selected is None or c["source"] in selected]

    def records(self, owner, source, kinds):
        self._scope(owner)
        if source != "chatgpt" or set(kinds) != {"personality_v4"}:
            raise ex.Refused("Unexpected verification records.")
        return self.metadata.reports


def read_controls(db, owner):
    """Enqueue in the caller's snapshot, without reading private report text."""
    return (db.execute("select private.profile_test_eligible(%s)", (owner,)),
            db.execute(ex.LINKS_SQL, (owner,)),
            db.execute(ex.PRESET_SQL, (owner,)),
            db.execute(REPORT_STATE_SQL, (owner,)))


def controls_snapshot(owner, files, controls):
    eligible, links, presets, reports = controls
    return Snapshot(owner, files, eligible.fetchall() == [(True,)], [r[0] for r in links],
                    [r[0] for r in presets], [r[0] for r in reports])


class Verifier:
    """One socket per project, a fresh transaction on every check, no locks during GETs."""
    def __init__(self, owner, connect, storage):
        self.owner, self.connect, self.storage = owner, connect, storage
        self._lock = Lock()
        self._db = None
        self._parts = {}
        self.rounds = self.connections = self.rows = 0
        self.connect_s = self.query_s = 0.0

    def close(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def _merge(self, delta):
        # Never expose a partial update or mutate a previous snapshot.
        parts = self._parts.copy()
        for part, signature, files in delta:
            if signature is None:
                parts.pop(part)
            else:
                parts[part] = (signature, files)
        inventory = {name: list(version) for _, group in parts.values()
                     for name, version in group.items()}
        self._parts = parts
        self.rows += sum(len(files or {}) for _, _, files in delta)
        return inventory

    def read(self, *, job=None):
        with self._lock:
            try:
                if self._db is None or self._db.closed:
                    start = monotonic()
                    self._db = self.connect()
                    self._db.autocommit = True
                    self.connections += 1
                    self.connect_s += monotonic() - start
                return self._read(self._db, job)
            except Exception:
                if self._db is not None:
                    self._db.close()
                    self._db = None
                raise

    def _read(self, db, job):
        start = monotonic()
        signatures = {part: sig for part, (sig, _) in self._parts.items()}
        with db.pipeline():
            db.execute("begin isolation level repeatable read read only")
            db.execute("set local time zone 'UTC'")
            db.execute("set local lock_timeout = '5s'")
            db.execute("set local statement_timeout = '15s'")
            scope = db.execute(PHOTO_SCOPE_SQL, (self.owner,))
            if job is None:
                controls = read_controls(db, self.owner)
            else:
                pending = db.execute(PENDING_SQL, (self.owner,))
            changes = db.execute(INVENTORY_SQL, (str(self.owner) + "/%", Jsonb(signatures)))
            db.execute("commit")
        self.rounds += 1
        self.query_s += monotonic() - start
        if job is not None:
            if pending.fetchall() != [(job["import_id"], job["revision"])]:
                raise ex.Refused("Job was superseded.")
        files = bind_files(self.storage, scope.fetchone(), self._merge(changes.fetchall()))
        return files if job is not None else controls_snapshot(self.owner, files, controls)
