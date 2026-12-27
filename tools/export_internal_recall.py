"""Read one consenting tester's current evidence into a new private directory.

Run from the repository root with PYTHONPATH=semantic/src and semantic's
postgres extra (also owner-images for Photos). Supply WRITTEN_DATABASE_URL,
SUPABASE_URL and SUPABASE_SECRET_KEY or SUPABASE_SERVICE_ROLE_KEY in the
environment. Omit --source on both commands for all connected eligible sources.
Use the same --owner-id and any explicit subset for prepare_internal_recall.py.
Its inputs are snapshot.json, consent.json and,
when selected, photos/ and photo-receipt.json. Keep the HMAC key separate.

Use --recheck instead of --output before each new session. An offline copy is
not continuing authorization. Neither mode writes to Supabase or calls a model.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID, uuid4

from private_storage import OBJECT_LIMIT, checked_root, expand_manifest, is_manifest_page
from prepare_internal_recall import (
    ACTIONS, CALENDARS, CONNECTED, DISTILLED, MEDIA_ACTIONS, RETAIL, SUPPORTED, VIDEO, VIDEO_ACTIONS,
    IMPORT_SCHEMA, LEGACY_SOURCES, SCHEMA, _active, _authorize, _bytes, _check_connections, _extra, _owner,
    _token, _utc, _validate_scope, hidden_photo, visible_photos,
)
from written_ontology.export_adapter import _default_calendar_classifier
from written_ontology.sol_calendar_context import _blocked, first_party_events, receipt_records
from written_ontology.sol_pipeline import _json
from written_ontology.sol_standalone import prepare_account


DECISION = "recall-consent.json"
IMPORT = "internal-import.json"


PRESET_SQL = """
            select jsonb_build_object('version', o.version, 'report', d.extra, 'connection', to_jsonb(c))
            from private.current_import_objects o
            join public.summary_distilled_records d
              on d.user_id = %s and d.source = 'chatgpt' and d.data_type = 'personality_v4'
             and d.item_id = 'current' and d.removed_at is null and d.extra->>'import_id' is not null
            join public.source_connections c on c.user_id = d.user_id and c.source = d.source
            join private.current_import_objects i on i.bucket_id = o.bucket_id
             and i.name = d.user_id::text || '/internal-import.json'
            where o.bucket_id = 'library-photos' and o.name = d.user_id::text || '/recall-consent.json'
              and o.updated_at < d.distilled_at and o.updated_at < i.updated_at
        """


LINKS_SQL = """
                select to_jsonb(c) from public.source_connections c
                where user_id = %s and source <> 'user' order by source
            """


class Refused(ValueError):
    """Only fixed, non-personal diagnostics may be shown to the operator."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward credentials, even on a redirect from Storage.


class Supabase:
    """Read from one project. Check evaluation eligibility separately from consent."""

    def __init__(self):
        self.base = os.environ["SUPABASE_URL"].rstrip("/")
        self.key = os.environ.get("SUPABASE_SECRET_KEY") or os.environ["SUPABASE_SERVICE_ROLE_KEY"]
        self.dsn = os.environ["WRITTEN_DATABASE_URL"]
        m = re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co", self.base)
        if not m or not self.key.strip() or not self.dsn.strip():
            raise Refused("Check the Supabase project and credentials.")
        self.ref = m[1]
        self.opener = build_opener(NoRedirect())
        self.storage_root = None

    def storage(self, owner, name):
        if name not in {DECISION, IMPORT, "manifest.json"} and not (_photo_name(name) or is_manifest_page(name)):
            raise Refused("Invalid Storage object name.")
        # Revalidate the generation whenever the export checks the user's decision.
        # The image and page reads between checks must all use that folder.
        if name in {DECISION, IMPORT}:
            roots = self.query("""select private.import_storage_root(%s)
                from private.current_import_objects
                where bucket_id='library-photos' and name=%s""", owner, f"{owner}/{name}")
            if len(roots) != 1 or self.storage_root is not None and self.storage_root != roots[0]:
                raise Refused("Import folder changed or unavailable.")
            self.storage_root = checked_root(owner, roots[0])
        root = checked_root(owner, self.storage_root)
        url = (f"{self.base}/storage/v1/object/authenticated/library-photos/{root}/{name}"
               f"?fresh={uuid4().hex}")
        req = Request(url, headers={"apikey": self.key, "Authorization": "Bearer " + self.key,
                                    "Cache-Control": "no-cache, no-store"})
        # Same per-object limit as the private bucket in migration 0488.
        limit = 65536 if name in {DECISION, IMPORT} else OBJECT_LIMIT
        with self.opener.open(req, timeout=45) as response:
            body = response.read(limit + 1)
            if response.status != 200 or not 0 < len(body) <= limit:
                raise Refused("Unsuccessful or oversized Storage read.")
        if name == "manifest.json":
            root = json.loads(body)
            if isinstance(root, dict) and "pages" in root:
                _owner(root, owner, required=False)
                if not _active(root) or not _active(_extra(root)):
                    raise Refused("Photo index is unavailable.")
            return expand_manifest(body, lambda page: self.storage(owner, page))
        return body

    def query(self, sql, *params):
        import psycopg
        with psycopg.connect(self.dsn, prepare_threshold=None, connect_timeout=15) as conn:
            conn.read_only = True
            # Supabase direct and pooler connection strings identify the project differently.
            host = conn.info.host
            if not (host == f"db.{self.ref}.supabase.co" or
                    (host.endswith(".pooler.supabase.com") and conn.info.user.endswith("." + self.ref))):
                raise Refused("Database and Storage must identify the same project.")
            # to_jsonb renders timestamptz in the session zone. Keep connection
            # timestamps in UTC for validation and byte-stable replay checks.
            conn.execute("set local time zone 'UTC'")
            return [r[0] for r in conn.execute(sql, params)]

    def collaborator(self, owner):
        return self.query("select private.profile_test_eligible(%s)", owner) == [True]

    def has_choice(self, owner):
        # A failed read must never fall back to a different file.
        present = self.query("""
            select exists (select 1 from private.current_import_objects
                where bucket_id = 'library-photos' and name = %s)
        """, f"{owner}/{DECISION}")
        if present == [True]:
            return True
        if present == [False]:
            return False
        raise Refused("Could not verify the previous source decision.")

    def _preset_rows(self, owner):
        return self.query(PRESET_SQL, owner)

    def superseded_preset(self, owner):
        # The app refreshes internal-import.json on launch. That timestamp alone
        # says nothing about whether the owner submitted a new Personality report.
        versions = self._preset_rows(owner)
        if len(versions) > 1:
            raise Refused("Ambiguous earlier profile test record.")
        if not versions:
            return None
        row = versions[0]
        link = row["connection"]
        _owner(link, owner)
        if not (_active(link) and _active(_extra(link)) and _active(row["report"])):
            return None
        return row["version"]

    def connections(self, owner, selected):
        if selected is None:
            return self.query(LINKS_SQL, owner)
        return self.query("""
            select to_jsonb(c) from public.source_connections c
            where user_id = %s and source = any(%s) order by source
        """, owner, sorted(selected))

    # Keep inactive parent calendars in memory until the child veto has run.
    RECORDS = """
        select to_jsonb(d) - 'removed_reason' from public.summary_distilled_records d
        where user_id = %s and source = %s and data_type = any(%s)
          and (removed_at is null or data_type = 'calendar')
        order by data_type, item_id
    """

    def records(self, owner, source, kinds):
        key = owner, source, tuple(sorted(kinds))
        if key in getattr(self, "_batch_rows", {}):
            return self._batch_rows[key]
        return self.query(self.RECORDS, owner, source, sorted(kinds))

    def image_names(self, owner):
        return set(self.query("""
            select split_part(name, '/', 2) from private.current_import_objects
            where bucket_id = 'library-photos' and split_part(name, '/', 1) = %s
            and name ~ '^[^/]+/[0-9a-f]{32}[.]jpg$'
        """, str(owner)))

    def current_x_pages(self, owner):
        # Capture time identifies the snapshot. Current pages already reflect
        # deletion notices, and disconnection or replacement removes the join.
        return self.query("""
            select jsonb_build_object('user_id', p.user_id, 'run_id', p.run_id,
                'captured_at', a.captured_at, 'endpoint', p.endpoint,
                'items', coalesce(p.raw_body::jsonb -> 'data', '[]'::jsonb))
            from public.x_replay_archive_pages p
            join public.x_replay_archives a using (user_id, run_id)
            join public.source_connections c on c.user_id = a.user_id and c.source = 'twitter'
            where a.user_id = %s and a.report is not null
              and a.captured_at = c.last_distilled_at
              and exists (select from private.x_replay_config where id and enabled and compliance_url is not null)
            order by p.endpoint, p.page_number
        """, owner)

def _photo_name(name):
    return isinstance(name, str) and re.fullmatch(r"[0-9a-f]{32}\.jpg", name)


def _routes(owner, grant, links):
    """Show every connection, including active sources with zero usable records."""
    prior = grant["schema"] == SCHEMA
    allowed = set(grant["allowed_sources"]) if prior else SUPPORTED
    routes = {}
    for link in links:
        _owner(link, owner)
        source = link["source"]
        if source == "user":
            continue
        if source in routes or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", source):
            raise Refused("Invalid or ambiguous connected source.")
        if not _active(link) or not _active(_extra(link)):
            route = "inactive or excluded"
        elif prior and source not in allowed:
            route = "outside saved source decision"
        elif source in SUPPORTED:
            route = "model"
        else:
            route = "no private model adapter"
        routes[source] = dict(route=route, reported=link.get("record_count"),
                              connected_at=link.get("connected_at"), updated=link.get("last_distilled_at"))
    return routes


def _state(remote, owner, selected, *, private_sol=False):
    if not remote.collaborator(owner):
        raise Refused("A current account eligible for profile testing is required.")
    # Only the operator's separately authorized private Sol workflow can
    # supersede the complete build 75 preset. Preserve narrower decisions,
    # withdrawals, and the independent live processor's rules.
    name, schema = (DECISION, SCHEMA) if remote.has_choice(owner) else (IMPORT, IMPORT_SCHEMA)
    raw = remote.storage(owner, name)
    grant = json.loads(raw)
    if not isinstance(grant, dict) or grant.get("schema") != schema:
        raise Refused("Unexpected profile test record.")
    preset_version = None
    if private_sol and schema == SCHEMA and grant.get("build") == "75":
        _validate_scope(owner, grant, None)
        if set(grant["allowed_sources"]) == LEGACY_SOURCES:
            preset_version = remote.superseded_preset(owner)
            if preset_version:
                raw = remote.storage(owner, IMPORT)
                grant = json.loads(raw)
                if not isinstance(grant, dict) or grant.get("schema") != IMPORT_SCHEMA:
                    raise Refused("Unexpected replacement import record.")
    automatic = selected is None
    _validate_scope(owner, grant, selected)
    links = remote.connections(owner, selected)
    if getattr(remote, "photo_cutoff", False):
        # The frozen input is bound to this connection. Later on-device
        # summarization can change its counts and timestamps independently.
        links = [dict(c, record_count=remote.inventory.photo_count,
                      last_distilled_at=c["connected_at"]) if c["source"] == "photos" else c
                 for c in links]
    routes = _routes(owner, grant, links) if automatic else None
    if automatic:
        selected = {s for s, r in routes.items() if r["route"] == "model"}
        _check_connections(owner, selected, links)
        links = [c for c in links if c["source"] in selected]
    if selected:
        _authorize(owner, grant, selected, {"owner_id": str(owner)}, links)
    if any(c["source"] not in selected for c in links):
        raise Refused("Unexpected source connection.")
    return raw, links, routes, preset_version


def record_types(source):
    if source in CALENDARS:
        kinds = {"calendar", "event"}
    elif source in RETAIL:
        kinds = {"purchased_product"} if source == "amazon" else {"purchased_product", "pet"}
    elif source in VIDEO:
        kinds = set(VIDEO_ACTIONS)
    elif source in MEDIA_ACTIONS:
        kinds = set(MEDIA_ACTIONS[source])
    else:
        kinds = DISTILLED[source]
    return kinds


def _summaries(remote, owner, source, *, internal=True):
    if source == "photos" and getattr(remote, "photo_cutoff", False):
        return []  # The pinned JPEGs and their manifest are the entire photo input.
    if source == "twitter":
        return []  # X is stored as a separate, replaceable archive.
    rows = _read_rows(remote, owner, source, record_types(source))
    if source == "chatgpt":
        return [row for row in rows if internal and row["item_id"] == "current"]
    if source in CALENDARS and not internal:
        # Preserve exclusion metadata until the shared classifier has checked
        # parent names, references and ownership, then drop excluded rows.
        classifier = _default_calendar_classifier()
        return [r for r in receipt_records(rows, source)
                if r["data_type"] != "calendar" or not _blocked(r, _extra(r), classifier)]
    if source == "youtube":
        now = datetime.now(timezone.utc)
        return [row for row in rows if not row.get("collected_at") or
                now - _utc(row["collected_at"]) < timedelta(days=30)]
    return rows


def _x_pages(remote, owner, links):
    link = next((c for c in links if c["source"] == "twitter"), None)
    if link is None:
        return []
    pages = []
    for page in remote.current_x_pages(owner):
        _owner(page, owner)
        if not _active(page) or not _active(_extra(page)):
            continue
        captured = _utc(page["captured_at"])
        if link.get("last_distilled_at") and captured != _utc(link["last_distilled_at"]):
            raise Refused("X archive does not match the current connection.")
        if page["endpoint"] not in {"following", "likes", "bookmarks", "authored"}:
            raise Refused("Unexpected X endpoint.")
        items = [item for item in page.get("items") or []
                 if _active(item) and _active(_extra(item)) and not item.get("withheld")]
        pages.append(dict(page, items=items))
    if len({(p.get("run_id"), p["captured_at"]) for p in pages}) > 1:
        raise Refused("Multiple X archives returned for one connection.")
    return pages


def _read_rows(remote, owner, source, kinds):
    rows = remote.records(owner, source, kinds)
    current = []
    for row in rows:
        _owner(row, owner)
        if row["source"] != source or row["data_type"] not in kinds:
            raise Refused("Wrong source or record type.")
        if source == "photos" and hidden_photo(row):
            continue
        # The live summary view permits SQL NULL. Other JSON values, even
        # falsey ones, must never silently discard malformed metadata.
        if row["extra"] is None:
            row["extra"] = {}
        elif not isinstance(row["extra"], dict):
            raise Refused("Unexpected summary format.")
        if _active(row) and _active(_extra(row)):
            current.append(row)
        elif row["data_type"] == "calendar":
            current.append(dict(row, excluded=True))  # veto child events
    return current


def _save(path, data):
    if not isinstance(data, bytes):
        data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    with path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)


def _photos(remote, owner, root, *, internal):
    from PIL import Image
    raw = remote.storage(owner, "manifest.json")
    manifest = json.loads(raw)
    _owner(manifest, owner, required=False)
    photos = visible_photos(manifest, internal=internal)
    if (not _active(manifest) or not _active(_extra(manifest)) or (not photos and not internal)
            or (not internal and manifest.get("photos_still_to_upload", 0) != 0)):
        raise Refused("Photo inventory is unavailable or incomplete.")
    directory = root / "photos"
    directory.mkdir(mode=0o700)
    hashes, missing, seen = {}, [], set()
    available = remote.image_names(owner) if internal and photos else None
    for row in photos:
        _owner(row, owner, required=False)
        name = row["file"]
        if (not _active(row) or not _active(_extra(row)) or row["kind"] not in ACTIONS
                or not _photo_name(name) or name in seen):
            raise Refused("Ineligible or duplicate photo entry.")
        seen.add(name)
        if available is not None and name not in available:
            missing.append(name)
            continue
        body = remote.storage(owner, name)
        digest = sha256(body).hexdigest()
        if row.get("sha256", digest) != digest:
            raise Refused("Photo checksum mismatch.")
        try:
            with Image.open(BytesIO(body), formats=("JPEG",)) as image:
                if image.format != "JPEG" or image.width * image.height > 16_777_216:
                    raise Refused("Expected a reduced-size JPEG.")
                image.load()
        except (OSError, Image.DecompressionBombError) as error:
            raise Refused("Expected a reduced-size JPEG.") from error
        _save(directory / name, body)
        hashes[name] = digest
    _save(directory / "manifest.json", raw)
    _save(root / "photo-receipt.json", dict(owner_id=str(owner), files=hashes, missing=missing,
                                           manifest_sha256=sha256(raw).hexdigest()))
    return raw


def same_manifest(before, after):
    """Only the root refresh timestamp is incidental. Preserve ordering and JSON types."""
    if before == after:
        return True
    original, latest = json.loads(before), json.loads(after)
    if not isinstance(original, dict) or not isinstance(latest, dict):
        return False
    for doc in (original, latest):
        doc.pop("written_at", None)
    return _json(original) == _json(latest)


def _verify(remote, owner, selected, state, manifest, *, private_sol=False, memory_regroup=False):
    current = _state(remote, owner, selected, private_sol=private_sol)
    if memory_regroup:
        # Only a first-party regroup may compare a newer app's cohort marker.
        # Validate the actual markers before ignoring their build difference.
        old, new = (json.loads(s[0]) for s in (state, current))
        for grant in (old, new):
            _validate_scope(owner, grant, selected)
            if grant["schema"] != IMPORT_SCHEMA:
                raise Refused("An internal import is required for this regroup.")
        if int(new["build"]) < int(old["build"]) or dict(new, build=old["build"]) != old:
            raise Refused("The archived internal import changed.")
        current = (state[0], *current[1:])
    if current != state:
        raise Refused("Import, source decision or connections changed. Discard this run.")
    if manifest is not None:
        latest = remote.storage(owner, "manifest.json")
        if latest != manifest and not (private_sol and same_manifest(manifest, latest)):
            raise Refused("Photo inventory changed. Discard this run.")


def live_observations(remote, *, owner_id, key):
    """Direct observations for the owner's first-party review, never a model packet.

    Build a fresh view per request. Do not persist, merge into the Sol benchmark,
    log or send the returned content to another service.
    """
    owner = UUID(str(owner_id))
    if not owner.int or len(key) < 16:
        raise Refused("Expected a participant and a private evidence key.")
    state = _state(remote, owner, None)
    if json.loads(state[0])["schema"] != IMPORT_SCHEMA:
        return []  # an older decision only covers its named model sources
    routes = state[2]
    local = {s for s in CONNECTED if routes.get(s, {}).get("route") == "model"}
    if routes.get("apple_calendar", {}).get("route") == "model":
        local.add("apple_calendar")
    now = datetime.now(timezone.utc)
    scoped = hmac.digest(key, owner.bytes, "sha256")
    cards = {}

    def observe(source, action, context, date, event):
        identity = "L" + _token(scoped, source, action, context, date, event)
        cards[identity] = dict(id=identity, source=source, action=action, context=context,
                               date=date, event=event)

    calendars = {}
    if "apple_calendar" in local:
        calendars["apple_calendar"] = _read_rows(remote, owner, "apple_calendar", {"calendar", "event"})
    if "google_calendar" in local:
        calendars["google_calendar"] = _read_rows(remote, owner, "google_calendar", {"calendar", "event"})
    for source, action, context, day, _, episode in first_party_events(calendars, now.isoformat())[0]:
        observe(source, action, context, day, "V" + _token(scoped, "calendar", episode))

    records, archives = [], []
    if "youtube" in local:
        kinds = {"subscription", "liked_video", "playlist_item", "playlist"}
        for row in _read_rows(remote, owner, "youtube", kinds):
            if not row.get("collected_at") or now - _utc(row["collected_at"]) >= timedelta(days=30):
                continue
            # Retain the supplied titles, creators and provider labels.
            # A video's publication date is never the date of a like.
            extra = _extra(row)
            records.append(dict(row, detail="", extra=extra))
    if "twitter" in local:
        pages = remote.current_x_pages(owner)
        for page in pages:
            _owner(page, owner)
            if not _active(page):
                continue
            _utc(page["captured_at"])  # Validate the capture timestamp.
            items = [i for i in page.get("items") or [] if _active(i) and _active(_extra(i))]
            archives.append(dict(endpoint=page["endpoint"], items=items))
    snapshot = dict(at=now.isoformat(), connections=sorted(local), records=records, archives=archives)
    for card in prepare_account(snapshot, scoped)[0]:
        if card["context"]:
            observe(card["source"], card["action"], card["context"], card["date"], card["event"])
    _verify(remote, owner, None, state, None)
    if "twitter" in local and remote.current_x_pages(owner) != pages:
        raise Refused("X archive changed during the review.")
    return list(cards.values())


def run(remote, *, owner_id, sources=None, output=None, recheck=None, before_records=None, memory_regroup=False):
    owner = UUID(str(owner_id))
    requested = None if sources is None else set(sources)
    if (owner.int == 0 or (requested is not None and not (requested and requested <= SUPPORTED))
            or (output is None) == (recheck is None)
            or (memory_regroup and (recheck is None or requested is not None))):
        raise Refused("Select an owner, supported sources and one mode.")
    if recheck is not None:
        if recheck.is_symlink() or (recheck / "photos").is_symlink():
            raise Refused("Expected the original export directory.")
        snapshot = json.loads(_bytes(recheck / "snapshot.json"))
        _owner(snapshot, owner)
        routes = json.loads(_bytes(recheck / "coverage.json")) if requested is None else None
        saved = (_bytes(recheck / "consent.json"), snapshot["connections"], routes,
                 snapshot.get("superseded_preset_version"))
        selected = {c["source"] for c in snapshot["connections"]}
        manifest = _bytes(recheck / "photos" / "manifest.json") if "photos" in selected else None
        _verify(remote, owner, requested, saved, manifest, private_sol=True, memory_regroup=memory_regroup)
        if before_records:
            before_records(selected)
        _verify_activity(remote, owner, snapshot, recheck, full=memory_regroup or bool(before_records))
        return
    if os.path.lexists(output):
        raise Refused("Choose a new private output directory.")
    state = _state(remote, owner, requested, private_sol=True)
    selected = {c["source"] for c in state[1]}
    if not selected:
        raise Refused("No eligible model sources among the current connections.")
    internal = json.loads(state[0])["schema"] == IMPORT_SCHEMA
    if before_records:
        before_records(selected)
    snapshot = dict(owner_id=str(owner), table="summary_distilled_records",
                    at=datetime.now(timezone.utc).isoformat(), connections=state[1],
                    records=[r for s in sorted(selected) for r in _summaries(remote, owner, s, internal=internal)],
                    archives=_x_pages(remote, owner, state[1]))
    if state[3]:
        snapshot["superseded_preset_version"] = state[3]
    with TemporaryDirectory(dir=output.parent, prefix=".recall-") as temp:
        stage = Path(temp)
        manifest = _photos(remote, owner, stage, internal=internal) if "photos" in selected else None
        _save(stage / "snapshot.json", snapshot)
        _save(stage / "consent.json", state[0])
        if state[2] is not None:
            _save(stage / "coverage.json", state[2])
        _verify(remote, owner, requested, state, manifest, private_sol=True)
        _verify_activity(remote, owner, snapshot, stage)
        if os.path.lexists(output):
            raise Refused("Output appeared during export. Choose a new directory.")
        stage.rename(output)
    return state[2]


def _verify_activity(remote, owner, snapshot, folder, *, full=False):
    # A post notice can change the archive while leaving the connection and
    # its timestamps untouched. Check actual contents before every handoff.
    links = snapshot["connections"]
    if any(link["source"] == "photos" for link in links) and (
            json.loads(_bytes(folder/"consent.json"))["schema"] == IMPORT_SCHEMA):
        receipt = json.loads(_bytes(folder/"photo-receipt.json"))
        _owner(receipt, owner)
        raw = _bytes(folder/"photos"/"manifest.json")
        visible = {r["file"] for r in visible_photos(json.loads(raw), internal=True)}
        present, missing = set(receipt["files"]), set(receipt["missing"])
        if (not _active(receipt) or receipt["manifest_sha256"] != sha256(raw).hexdigest()
                or present | missing != visible or present & missing):
            raise Refused("Photo receipt does not match the visible inventory.")
        live = remote.image_names(owner) if visible else set()
        if present - live or missing & live:
            raise Refused("Photo availability changed. Rebuild the private export.")
    if _x_pages(remote, owner, links) != snapshot.get("archives", []):
        raise Refused("X archive changed. Rebuild the private export.")
    sources = ({link["source"] for link in links} - {"twitter"}
               if full else ("youtube","chatgpt","health"))
    for source in sources:
        if any(link["source"] == source for link in links):
            saved = [r for r in snapshot["records"] if r["source"] == source]
            if _summaries(remote, owner, source) != saved:
                raise Refused("Source records changed or expired. Rebuild the private export.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--owner-id", required=True, type=UUID)
    p.add_argument("--source", dest="sources", action="append", choices=sorted(SUPPORTED))
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--recheck", type=Path)
    args = p.parse_args()
    try:
        routes = run(Supabase(), **vars(args))
    except Refused as exc:
        p.exit(1, f"Export refused. {exc}\n")
    except Exception:
        # psycopg and HTTP exceptions can contain the DSN, URL or participant data.
        p.exit(1, "Export refused. Check the credentials, permissions, dependencies and source state.\n")
    for source, row in (routes or {}).items():
        print(source, row["route"], row["reported"], "reported records")
    print("Current authorization verified." if args.recheck else "Private export complete.")


if __name__ == "__main__":
    main()
