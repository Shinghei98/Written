"""Bind an authorized export once, then verify fresh source versions before use.

For a real job require the exact pending job. A read-only sample has no queue
entry, so it must pass the pilot's pending/recent enrollment test instead.
Never share a connection, stamp or validity window between owners or runs.
"""
from datetime import datetime, timedelta, timezone
import json
from threading import Lock
from time import monotonic

import export_internal_recall as ex
import sol_workload as workload


# The job revision covers connections, active X pages and image versions,
# including any frozen manifest. Also check the selected record contents,
# legacy flat manifests and all controls that could supersede a grant.
STAMP = """
with scope as materialized (
    select u.id, private.personality_revision(u.id) as rev
      from public.users u
      join private.current_import_objects o on o.owner_id=u.id::text and o.bucket_id='library-photos'
                             and o.name=u.id::text||'/internal-import.json'
      left join private.personality_jobs j on j.user_id=u.id
     where u.id=%(owner)s and private.profile_test_eligible(u.id)
       and o.version is not null
       and (%(marker)s::text is null or o.version::text=%(marker)s)
       and case when %(job)s::text is not null then
                j.import_id::text=%(job)s and j.revision=%(revision)s
                and j.ready_at<=now() and j.completed_at is null
           else %(since)s::timestamptz is not null and (
                (j.user_id is not null and j.completed_at is null) or exists (
                  select from public.source_connections c where c.user_id=u.id and c.source<>'user'
                    and greatest(c.connected_at,c.last_distilled_at,o.created_at)
                        >=greatest(%(since)s::timestamptz,j.completed_at))) end
), fingerprints as (
    select d.source, encode(sha256(convert_to(string_agg(
        encode(sha256(convert_to((to_jsonb(d)-'removed_reason')::text,'UTF8')),'hex'),
        '' order by d.data_type,d.item_id),'UTF8')),'hex') signature
      from public.summary_distilled_records d join scope s on s.id=d.user_id
     where d.source=any(%(names)s::text[]) and (d.removed_at is null or d.data_type='calendar')
     group by d.source
)
select s.rev, (select jsonb_object_agg(source,signature) from fingerprints),
       (select encode(sha256(convert_to(jsonb_agg(jsonb_build_array(
                   o.name,o.owner_id,o.version,o.metadata->>'size',o.updated_at)
                   order by o.name)::text,'UTF8')),'hex')
          from private.current_import_objects o where o.bucket_id='library-photos'
           and o.name like s.id::text||'/%%' and
            (split_part(o.name,'/',2) in ('internal-import.json','recall-consent.json')
              or ('photos'=any(%(names)s::text[]) and split_part(o.name,'/',2) like 'manifest%%'))),
       case when 'twitter'=any(%(names)s::text[]) then
            exists(select from private.x_replay_config where id and enabled and compliance_url is not null)
            and exists(select from public.x_replay_archives a join public.source_connections c
                on c.user_id=a.user_id and c.source='twitter' and a.captured_at=c.last_distilled_at
                where a.user_id=s.id and a.report is not null) end
  from scope s where %(revision)s::text is null or s.rev=%(revision)s
"""


class Changed(ex.Refused):
    """A successfully read snapshot no longer authorizes this run."""


def _expiry(folder):
    # A row can expire without any database write. Bound even a shared
    # dispatch window by the earliest deadline among the admitted inputs.
    snapshot = json.loads(ex._bytes(folder/"snapshot.json"))
    ends = []
    def check(row):
        for item in (row, ex._extra(row)):
            if item.get("expires_at"):
                end = datetime.fromisoformat(item["expires_at"])
                if end.tzinfo is None:
                    raise Changed("Invalid source deadline")
                ends.append(end)
    check(json.loads(ex._bytes(folder/"consent.json")))
    for row in snapshot["connections"] + snapshot["records"]:
        check(row)
        if row.get("source") == "youtube" and row.get("collected_at"):
            ends.append(ex._utc(row["collected_at"]) + timedelta(days=30))
    for page in snapshot.get("archives", []):
        check(page)
        for item in page.get("items", []):
            check(item)
    if any(c["source"]=="photos" for c in snapshot["connections"]):
        manifest = json.loads(ex._bytes(folder/"photos"/"manifest.json"))
        check(manifest)
        for row in ex.visible_photos(manifest, internal=True):
            check(row)
    return min(ends, default=None)


class SourceGuard:
    """One fresh read-only snapshot per dispatch group, and a forced final check."""
    def __init__(self, project, connect, *, job=None, since=None):
        if (job is None) == (since is None):
            raise ValueError("Expected a job or a scoped pilot sample")
        self.project, self.connect = project, connect
        self.params = dict(owner=project.owner, marker=getattr(project,"version",None),
                           job=job["import_id"] if job else None,
                           revision=job["revision"] if job else None, since=since)
        self.lock = Lock()
        self.socket = self.expected = self.expires = None
        self.until = 0
        self.stopped = True
        self.rounds = 0

    def close(self):
        with self.lock:
            self.stopped = True
            if self.socket is not None:
                self.socket.close()
                self.socket = None

    def connection(self):
        if self.socket is None:
            db = self.socket = self.connect()
            db.autocommit = True
            with db.pipeline():
                db.execute("set default_transaction_read_only=on")
                db.execute("set time zone 'UTC'")
                db.execute("set lock_timeout='5s'")
                db.execute("set statement_timeout='15s'")
        return self.socket

    def _stamp(self, cursor):
        self.rounds += 1
        rows = cursor.fetchall()
        if len(rows) != 1 or not rows[0][0] or not rows[0][2]:
            raise Changed("Import is no longer current")
        return rows[0]

    def bind(self, db, view, folder, *, sources=None, create=False, image_only=False):
        """The caller holds a repeatable-read transaction for this entire call.

        Preload only authorized row types *after* the normal grant check. A
        single pipeline avoids a separate network wait per summary source.
        Keep all existing eligibility filters and exact export comparisons.
        """
        if self.expected is not None or view.project is not self.project or view.db is not db:
            raise ValueError("Invalid source snapshot binding")
        if image_only and self.params["job"] is not None:
            raise ValueError("A live job requires its full scope")
        self.project.check_membership()
        owner = self.project.owner
        def preload(selected):
            if view.photo_cutoff:
                # The job revision covers the frozen manifest and pinned
                # Storage versions. Live summary rows and later manifests
                # do not belong to this investigation.
                selected = selected - {"photos"}
            self.params["names"] = sorted(selected)
            kinds = {s:tuple(sorted(ex.record_types(s))) for s in selected
                     if s != "twitter" and not (image_only and s == "photos")}
            with db.pipeline():
                stamp = db.execute(STAMP, self.params)
                pending = {(owner,s,types):db.execute(ex.Supabase.RECORDS,(owner,s,list(types)))
                           for s,types in sorted(kinds.items())}
            self.expected = self._stamp(stamp)
            view._batch_rows = {k:[r[0] for r in c.fetchall()] for k,c in pending.items()}
        self.until = monotonic()+10
        try:
            ex.run(view, owner_id=owner, sources=sources, before_records=preload,
                   **({"output":folder} if create else {"recheck":folder}))
        finally:
            view.__dict__.pop("_batch_rows",None)
        self.expires = _expiry(folder)
        self._valid()
        self.stopped = False

    def _valid(self):
        self.project.check_membership()
        if self.expires is not None and datetime.now(timezone.utc) >= self.expires:
            self.stopped = True
            raise Changed("A verified source expired")

    def local(self):
        """Private intermediate files only. A dispatch or publication must use __call__."""
        with self.lock:
            if self.stopped or self.expected is None:
                raise Changed("Inactive source check")
            self._valid()

    def __call__(self, *, force=False, publication=None):
        start = workload._ms()
        with self.lock:
            if self.stopped or self.expected is None:
                raise Changed("Inactive source check")
            self._valid()
            now = monotonic()
            if publication is None and not force and now < self.until:
                workload.event(self.project, "guard_reused", start=start)
                return
            # Fail closed, including on timeout. Never advance the lease from
            # the end of a slow query or across a publication boundary.
            self.stopped = True
            db = publication if publication is not None else self.connection()
            if self._stamp(db.execute(STAMP, self.params)) != self.expected:
                raise Changed("Verified sources changed")
            self._valid()
            self.until = now + 10
            self.stopped = publication is not None
            workload.event(self.project, "guard_query", start=start, publication=publication is not None)
