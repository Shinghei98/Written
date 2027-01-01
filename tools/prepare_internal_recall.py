"""Prepare a fresh, private Sol recall run from a verified internal tester export.

Run from the repository root with PYTHONPATH=semantic/src. Use the current
summary snapshot from snapshot_distillation.py and a separate --connections
array from source_connections, or embed the connections in the snapshot.
Each record and connection carries user_id (or owner_id) and source. A trusted
export can also provide already minimized {action,context,date,event} records.
Use the app codes in SUPPORTED below. Music-library and Apple Music connections
are separate. Omit --source for the complete verified internal export.
Internal imports use all active calendars and full image context even for a
subset. --full-context expands the older, source-specific receipt format.
Scan metadata and subscription status describe coverage, not user actions.
Do not supply a previous prediction, profile, OCR file or answer key.

For the native LibraryPhotoUploader manifest, --photos points at the verified
library-photos/<owner>/ export. --photo-receipt is a trusted export-side
{owner_id,manifest_sha256,files:{filename:sha256}} linked to that same folder.
The iOS filename hashes a local asset ID, not JPEG bytes. Alternatively use a
verified enriched manifest with owner_id on it and on every row, and sha256 on
each row. Optional event values identify a common outing across capture days.
The operator verifies the internal cohort, current connections and any prior decision before each run.
This script cannot authenticate an arbitrary local file or contact the service.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID
import personality_reply

from written_ontology.sol_evidence import CALENDARS as LEGACY_CALENDARS, SOURCES, _clean, prepare as minimize, purchase_order
from written_ontology.sol_calendar_context import internal_events
from written_ontology.sol_local import _eligible, _extra
from written_ontology.sol_personal import _text
from written_ontology.sol_pipeline import MODEL, _json
from written_ontology.sol_recall import DIRECT, INTERNAL_SCHEMA as SCHEMA, TEXT, screening, sha, source_index
from written_ontology.sol_standalone import document, inactive, prepare_account, text

# Keep the scope of older receipts separate from the internal cohort.
IMPORT_SCHEMA = "written-internal-import-v1"
CALENDARS = LEGACY_CALENDARS | {"google_calendar"}
CONNECTED = {"google_calendar", "youtube", "twitter"}
RETAIL = {"amazon", "chewy", "petsmart", "petco"}
VIDEO = {"prime_video", "netflix", "crunchyroll"}
LEGACY_SOURCES = SOURCES | RETAIL | VIDEO | {"music_library", "apple_podcasts", "twitch"}
SUPPORTED = LEGACY_SOURCES | CONNECTED | {"location", "chatgpt", "health"}
# The assistants share one replaceable connection in storage. Only the
# current response's provider is an evidence source for this run.
PERSONALITY_PROVIDERS = {"chatgpt", "claude", "gemini", "muse"}
MEDIA_ACTIONS = {
    "apple_podcasts": {"podcast_show": "Show in library", "podcast_episode": "Episode in library"},
    "twitch": {"followed_channel": "Followed channel", "followed_game": "Game among followed channels"},
}
VIDEO_ACTIONS = {"viewing": "Watched", "rating": "Rating", "watchlist": "Watchlist entry",
                 "my_list": "Saved to list", "custom_list": "Saved to list"}
DISTILLED = {
    # HealthKitDistiller uploads these four types. Age describes coverage,
    # not an activity. Biological sex stays on the device.
    "health": {"workout", "activity_day", "activity_hour", "age"},
    "chatgpt": {"personality_v4"},
    "youtube": {"subscription", "liked_video", "playlist_item", "playlist"},
    "apple_music": {"library_song", "library_album", "library_artist", "library_music_video",
                    "library_playlist", "playlist_item", "recently_added", "recently_played",
                    "heavy_rotation", "rating"},
    "music_library": {"library_song"},
    "photos": {"photo_label", "photo_animal", "album", "photo_summary"},
    "location": {"place"},
    "steam": {"owned_game", "recently_played"},
    "duolingo": {"course", "achievement", "streak"},
}
ACTIONS = {"captured": "Camera capture", "screenshot": "Screenshot", "saved": "Saved image"}
PHOTO_VISIBILITY = "visible-only-v1"
PILOT_PHOTO_POLICY = "visible-library-v1"
LEGACY_PHOTO_POLICY = "visible-timeline-500-v1"


def hidden_photo(row):
    """A visibility veto applies to the whole asset, including nested importer fields."""
    for key in ("hidden", "isHidden", "is_hidden"):
        if key in row and str(row[key]).strip().lower() not in {"0", "false", "no"}:
            return True
    for key in ("extra", "metadata"):
        nested = row.get(key)
        if isinstance(nested, str):
            nested = json.loads(nested) if nested.lstrip().startswith("{") else _extra({"extra": nested})
        if isinstance(nested, dict) and hidden_photo(nested):
            return True
    return False


def visible_photos(manifest, *, internal):
    """Filter after page verification. Never rewrite the bytes bound to the receipt."""
    if internal and manifest.get("visibility") != PHOTO_VISIBILITY:
        raise ValueError("Reconnect Photos to supply a visible-only inventory")
    rows = manifest.get("photos")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Invalid photo inventory")
    hidden = {r.get("file") for r in rows if hidden_photo(r)}
    return [r for r in rows if r.get("file") not in hidden]


def _bytes(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular, non-symlink input file")
    return path.read_bytes()


def _owner(row, owner, *, required=True):
    ids = [row[k] for k in ("user_id", "owner_id") if k in row]
    if (required and not ids) or any(UUID(str(i)) != owner for i in ids):
        raise ValueError("Missing or mismatched participant identity")


def _active(row):
    blocked = {"synthetic", "fixture", "excluded", "revoked", "inactive", "removed",
               "deleted", "disconnected", "withdrawn", "simulated", "mock"}
    return (not inactive(row) and _eligible(row, {}) and row.get("active", True) is True
            and row.get("is_active", True) is True
            and not any(str(row.get(k, "")).strip().lower() in blocked for k in
                        ("origin", "status", "connection_status", "provenance"))
            and not any(str(row.get(k, "")).strip().lower() in {"1", "true", "yes"} for k in
                        ("is_deleted", "is_revoked", "is_removed", "exclude_from_profile"))
            and not row.get("disconnected_at") and not row.get("withdrawn_at"))


def _utc(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() != timedelta(0) or dt > datetime.now(timezone.utc):
        raise ValueError("Expected an existing UTC timestamp")
    return dt


def _grant(owner, consent, selected):
    """Check the internal build record or a previous explicit source decision."""
    if not isinstance(consent, dict):
        raise ValueError("Expected an internal import record or source decision")
    _owner(consent, owner)
    if consent.get("schema") == IMPORT_SCHEMA:
        # Build 76 introduced this internal cohort marker. No per-source decision
        # is created. _authorize still requires each current connection.
        build = consent.get("build")
        if (set(consent) != {"schema", "owner_id", "purpose", "build"}
                or not isinstance(build, str) or not re.fullmatch(r"[1-9][0-9]+", build)
                or int(build) < 76 or consent.get("purpose") != "private_profile_evaluation"
                or not selected or not selected <= SUPPORTED):
            raise ValueError("Ineligible internal import or source selection")
        return
    allowed = consent.get("allowed_sources")
    if (consent.get("schema") != SCHEMA or "owner_id" not in consent
            or consent.get("purpose") != "private_profile_evaluation" or consent.get("model") != MODEL
            or consent.get("active") is not True or not _active(consent)
            or not isinstance(allowed, list) or not all(isinstance(s, str) for s in allowed)
            or len(set(allowed)) != len(allowed) or not set(allowed) <= LEGACY_SOURCES
            or not selected or not selected <= set(allowed) or not isinstance(consent.get("issued_at"), str)):
        raise ValueError("Ineligible consent or source selection")
    _utc(consent["issued_at"])


def _authorize(owner, consent, selected, snapshot, connections):
    _grant(owner, consent, selected)
    _owner(snapshot, owner)
    if not _active(snapshot):
        raise ValueError("Inactive participant snapshot")
    _check_connections(owner, selected, connections)


def _validate_scope(owner, grant, requested):
    """Validate the decision before reading connections, including in automatic mode."""
    if not isinstance(grant, dict):
        raise ValueError("Expected a participant import or source decision")
    if requested is None:
        available = SUPPORTED if grant.get("schema") == IMPORT_SCHEMA else grant.get("allowed_sources")
        requested = set(available or ())
    _grant(owner, grant, requested)


def _check_connections(owner, selected, connections):
    if not isinstance(connections, list):
        raise ValueError("Expected an independent array of current owner connections")
    current = set()
    for c in connections:
        _owner(c, owner)
        src = c["source"]
        if src not in selected:
            continue
        # public.source_connections exists only while connected. Manually
        # prepared connection rows must instead give an explicit active flag.
        if "active" not in c and "is_active" not in c:
            if not c.get("connected_at"):
                raise ValueError("Connection needs explicit activity or a connection timestamp")
            _utc(c["connected_at"])
        if src in current or not _active(c) or not _active(_extra(c)):
            raise ValueError("Ambiguous or ineligible source connection")
        current.add(src)
    if current != selected:
        raise ValueError("Selected source has no current connection")


def _date(value):
    if not value:
        return None
    if " to " in value:
        start, end = map(_date, value.split(" to "))
        if not start or not end or start > end:
            raise ValueError("Invalid date range")
        return start + " to " + end
    if re.fullmatch(r"\d{4}-\d{2}", value):
        datetime.fromisoformat(value + "-01")
        return value
    when = datetime.fromisoformat(value)
    if when.tzinfo:
        when = when.astimezone(timezone.utc)
    return when.date().isoformat()


def _token(key, *parts):
    return hmac.new(key, _json(parts).encode(), sha256).hexdigest()[:24]


def _personality_provider(extra):
    provider = extra.get("provider", "chatgpt")  # Original ChatGPT imports predate this field.
    if not isinstance(provider, str) or provider not in PERSONALITY_PROVIDERS:
        raise ValueError("Unknown Personality provider")
    return provider


def _copied_observation(line):
    """Read smart-quoted V4 columns without changing quotes inside the description."""
    if not line.endswith("]"):
        raise ValueError("Incomplete Personality observation")
    columns = [part.strip() for part in line[1:-1].split(",", 5)]
    result = []
    for value in columns:
        if value == "null":
            result.append(None)
            continue
        if len(value) < 2 or not value.startswith("“") or not value.endswith("”"):
            raise ValueError("Invalid Personality column")
        inner = value[1:-1]
        depth = 0
        for char in inner:
            depth += (char == "“") - (char == "”")
            if depth < 0:
                raise ValueError("Unexpected Personality column boundary")
        if depth:
            raise ValueError("Unclosed Personality quotation")
        result.append(inner)
    return result


def _personality(row, key):
    """Project V4 observations or one explicitly marked, unverified AI report."""
    provider = row["provider"]
    import_id = row["extra"]["import_id"]
    if not UUID(import_id).int or str(UUID(import_id)) != import_id:
        raise ValueError("Invalid Personality import identifier")
    if row["extra"].get("format") == "ai_report_v1":
        # Report paragraphs all come from one model response. They cannot establish
        # independent events or the participant's own statements.
        detail = row["detail"]
        if not isinstance(detail, str) or "\n" in detail or row["extra"].get("provider") != provider:
            raise ValueError("Expected one AI report with an explicit provider")
        fields = json.loads(detail)
        if (not isinstance(fields, list) or len(fields) != 6
                or fields[:5] != ["e01", None, None, None, "ai_report"]
                or not isinstance(fields[5], str) or "\0" in fields[5]):
            raise ValueError("Invalid Personality AI report")
        # Remove the potentially identifying title before collapsing whitespace.
        original = fields[5].lstrip("\ufeff").strip()
        body = personality_reply.reply(original)
        # A pasted transcript has already been split at the end of the prompt.
        # Its first remaining line can be part of the actual response.
        echoed = body != original
        # The full private reply remains available for first-person drafting.
        # Neither writing notes nor invented examples are observations for Sol.
        body, _ = personality_reply.split_voice(body)
        lines = body.splitlines()
        if echoed and not lines[0].lstrip().startswith("#"):
            lines.insert(0, "AI report")
        # iOS can wrap a smart-quoted V4 paste as prose. Only recover a complete
        # block of rows and pass it through the ordinary V4 validation below.
        rows = [line.strip() for line in lines[1:] if line.strip()]
        if (echoed and len(rows) > 2 and rows[0].lower() in {"```", "```jsonl", "```json", "```ndjson"}
                and rows[-1] == "```"):
            rows = rows[1:-1]
        if rows and lines[0] == "AI report" and all(re.match(r'^\[\s*“e[0-9]+”\s*,', line) for line in rows):
            entries = map(_copied_observation, rows)
        elif echoed and rows and all(re.match(r'^\[\s*"e[0-9]+"\s*,', line) for line in rows):
            entries = map(json.loads, rows)
        else:
            body = text(" ".join(rows))
            if not body:
                raise ValueError("Missing Personality AI report body")
            yield dict(source=provider, action="Unverified AI interpretation", context=body,
                       date=None, event=None, observation="e01")
            return
    else:
        entries = map(json.loads, row["detail"].split("\n"))
    seen = set()
    for fields in entries:
        if not isinstance(fields, list) or len(fields) != 6:
            raise ValueError("Expected six Personality observation fields")
        eid, conversation, episode, date, kind, description = fields
        for label, prefix in ((eid, "e"), (conversation, "[sm]"), (episode, "g")):
            if label is None and prefix != "e":
                continue
            if not isinstance(label, str) or not re.fullmatch(prefix + r"(?=0*[1-9])[0-9]{2,}", label):
                raise ValueError("Invalid Personality observation identifier")
        if date is not None:
            if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?", date):
                raise ValueError("Invalid Personality conversation date")
            datetime.fromisoformat(date + {4: "-01-01", 7: "-01", 10: ""}[len(date)])
        if (eid in seen or kind not in ("said", "did", "chat", "plan", "draft")
                or not isinstance(description, str) or "\0" in description or not text(description)):
            raise ValueError("Invalid Personality observation")
        seen.add(eid)
        yield dict(source=provider, action=kind, context=text(description), date=date,
                   observation=eid, event="V"+_token(key, provider, episode) if episode else None)


def _records(snapshot, owner, selected, key, at, full_context, *, internal=False):
    rows, ready, calendars = [], [], []
    personality = None
    if snapshot.get("table", "summary_distilled_records") != "summary_distilled_records":
        raise ValueError("Export the current summary, not historical versions")
    for outer in snapshot["records"]:
        _owner(outer, owner)
        src = outer["source"]
        if src not in selected:
            continue
        payload = outer.get("payload", {})
        _owner(payload, owner, required=False)
        if payload.get("source", src) != src:
            raise ValueError("Conflicting record sources")
        row = {**outer, **payload}
        if src == "photos" and (hidden_photo(outer) or hidden_photo(payload)):
            continue
        row["extra"] = _extra(row)
        if any(not _active(x) for x in (outer, _extra(outer), payload, row["extra"])):
            if src in CALENDARS and row.get("data_type") == "calendar":
                calendars.append(dict(row, excluded=True))  # preserve parent vetoes
            continue
        if src == "chatgpt":
            if not internal or outer.get("data_type") != "personality_v4" or outer.get("item_id") != "current":
                continue
            if personality is not None or payload:
                raise ValueError("Expected a single current Personality summary")
            # _extra drops explicit nulls. Only a missing provider is a legacy import.
            raw = outer.get("extra")
            provider = _personality_provider(raw if isinstance(raw, dict) else row["extra"])
            personality = dict(row, provider=provider)
            ready.extend(_personality(personality, key))
            continue
        if src in CALENDARS:
            calendars.append(row)
            continue
        if "action" in row and "context" in row and not row.get("data_type"):
            if src in {"photos", "location", "health"}:  # structured fields only
                continue
            if not all(isinstance(row[k], str) and text(row[k]) for k in ("action", "context")):
                raise ValueError("Expected an observed action and permitted context")
            event = row.get("event")
            ready.append(dict(source=src, action=text(row["action"]), context=text(row["context"]),
                              date=_date(row.get("date")), event="V"+_token(key, event) if event else None))
            continue
        kind = row.get("data_type")
        row.setdefault("item_id", row.get("source_record_id"))
        row.setdefault("creator", "")
        if src == "youtube" and kind in DISTILLED["youtube"]:
            # Keep action time separate from video publication and collection.
            if row.get("collected_at") and _utc(at) - _utc(row["collected_at"]) >= timedelta(days=30):
                continue
            rows.append(row)
        elif src in VIDEO or src in MEDIA_ACTIONS:
            action = (VIDEO_ACTIONS if src in VIDEO else MEDIA_ACTIONS[src]).get(kind)
            if action and text(row.get("name")):
                date = row.get("detail") if kind == "viewing" else row["extra"].get("followed_at")
                description = [text(row.get("name")), text(row.get("creator"))]
                if kind == "rating":
                    description.append(text(row.get("detail")))
                if kind == "podcast_episode" and row["extra"].get("progress"):
                    description.append("Resume fraction=" + text(row["extra"]["progress"]))
                ready.append(dict(source=src, action=action, context=" · ".join(filter(None, description)),
                                  date=_date(date), event="V"+_token(key, src, kind, row["item_id"])
                                  if row["item_id"] else None))
        elif src in RETAIL and kind == "purchased_product":
            order = purchase_order(src, row["item_id"], row.get("name"), row["extra"])
            context = text(row.get("name"))
            if internal and src == "amazon":
                fields = [context, text(row.get("detail")), text(row.get("creator"))]
                fields.extend(f"{k}={text(row['extra'][k])}" for k in
                              ("asin", "brand", "category", "quantity", "status", "description")
                              if text(row["extra"].get(k)))
                context = " · ".join(dict.fromkeys(filter(None, fields)))
            ready.append(dict(source=src, action="Ordered", context=context,
                              date=_date(row["extra"].get("ordered")),
                              event="V"+_token(key, src, order) if order else None))
        elif src in RETAIL - {"amazon"} and kind == "pet":
            # The two retail importers encode species/breed in creator and
            # detail. A saved profile is not a purchase or proof of ownership.
            category = _text(row.get("detail")) or _text(row.get("creator"))
            ready.append(dict(source=src, action="Saved pet profile",
                              context=category or "Species and breed unspecified",
                              date=None, event=None))
        elif kind in DISTILLED.get(src, ()):
            if kind in {"album", "library_playlist"}:
                row["name"] = (text if internal and kind == "album" else _text)(row.get("name"))
                if not row["name"]:
                    continue
                row["creator"] = row["detail"] = ""
            if kind == "photo_summary":
                row["name"], row["detail"] = "Photo library", ""
            if kind == "playlist_item":
                row["detail"] = ""
            rows.append(row)
    if calendars and internal:
        groups = defaultdict(list)
        for entry in calendars:
            groups[entry["source"]].append(entry)
        for src, action, ctx, day, _, episode in internal_events(groups, at)[0]:
            ready.append(dict(source=src, action=action, context=ctx, date=day,
                              event="V" + _token(key, "calendar", episode)))
    elif calendars:
        mode = "owner_calendar_context_sol" if full_context else "owner_private_sol"
        grants = dict.fromkeys(selected & CALENDARS, mode)
        ready.extend(minimize(dict(at=at, connections=sorted(grants), records=calendars),
                              grants, key, full_context=full_context)[0])
    archives = []
    if internal and "twitter" in selected:
        for page in snapshot.get("archives", ()):
            _owner(page, owner)
            if _active(page) and _active(_extra(page)):
                archives.append(dict(page, items=[item for item in page["items"]
                                                  if _active(item) and _active(_extra(item))]))
    projected = prepare_account(dict(at=at, connections=sorted(selected), records=rows,
                                     archives=archives), key, internal=internal)[0]
    # The legacy vocabulary filter suppresses whole purchases and calendar
    # records on a nickname, a keyword or length alone. Internal inputs use
    # field-level extraction above, independent of those subject words.
    result = []
    expanded = CALENDARS | CONNECTED | {"amazon", "photos", "health"} | PERSONALITY_PROVIDERS if internal else set()
    for r in ready + projected:
        # Only typed, field-sanitized catalogue rows qualify. Unstructured
        # uploads, playlist names and older receipts keep their existing scope.
        clean = text if r["source"] in expanded or (internal and "music" in r) else _clean
        if clean(r["context"]) and clean(r["action"]):
            result.append(r)
    return result, personality


def _part(c):
    src = c["source"]
    if src == "health":
        return "motion"
    if src in {"apple_music", "music_library"}:
        return "albums" if c["action"] in {"Library artist", "Library album", "Library playlist"} else "tracks"
    if src in VIDEO or src == "youtube":
        return "video"
    if src in CALENDARS:
        return "calendar"
    if src in RETAIL:
        return "purchases"
    return "photoindex" if src == "photos" else "other"


def _scan_images(scratch, staged):
    """Use fresh local OCR only. Never trust captions or OCR in the source export."""
    folder = scratch / "jpg"
    out = scratch / "readings.json"
    if sys.platform == "darwin" and shutil.which("swift"):
        # Swift needs a manifest for just the files that still need recognition.
        manifest = scratch / "ocr-manifest.json"
        document(manifest, {"photos": staged})
        subprocess.run(["swift", "-module-cache-path", str(scratch/"swift-cache"),
                        str(Path(__file__).with_name("owner_photo_check.swift")),
                        str(manifest), str(folder), "--packet-text", str(out)],
                       check=True, stdout=subprocess.DEVNULL)
        found = {}
        expected = {r["file"] for r in staged}
        for reading in json.loads(_bytes(out)):
            name, lines = reading["file"], reading["text"]
            if name not in expected or name in found or not isinstance(lines, list) or not all(
                    isinstance(line, str) for line in lines):
                raise ValueError("Unexpected local OCR response")
            found[name] = lines
        return found
    if binary := shutil.which("tesseract"):
        found = {}
        for row in staged:
            read = subprocess.run([binary, str(folder/row["file"]), "stdout"], capture_output=True, text=True)
            if not read.returncode:
                found[row["file"]] = read.stdout.splitlines()
        return found
    return {}  # All images still require direct visual review. Report unavailable OCR.


def stage_image(scratch, i, row, data, key, *, internal, occurrences):
    """Project each image into the signed inventory."""
    from PIL import Image, ImageOps
    alias = f"{i:012x}" + "0"*20 + ".jpg"
    path = scratch/"jpg"/alias
    try:
        image = Image.open(BytesIO(data), formats=("JPEG",))
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("Expected a reduced-size JPEG") from error
    with image as img:
        if img.format != "JPEG" or img.width * img.height > 16_777_216:
            raise ValueError("Expected a reduced-size JPEG")
        try:
            img.load()
        except OSError as error:
            raise ValueError("Expected a reduced-size JPEG") from error
        if internal and not img.getexif() and not img.info.get("comment"):
            path.write_bytes(data)
        else:
            clean = ImageOps.exif_transpose(img).convert("RGB")
            clean.info.clear()
            clean.save(path, "JPEG", quality=93)
    day = _date(row.get("created"))
    supplied = row.get("event")
    event = supplied if isinstance(supplied, str) and supplied.strip() else None
    card = dict(id=f"P{i:04d}", source="photos", action=ACTIONS[row["kind"]],
                context="", photo=True, date=day, event="V"+_token(key, event) if event else None,
                image_sha256=sha(path))
    digest = sha256(data).hexdigest()
    if internal and digest != card["image_sha256"]:
        # Different uploads can become identical only after stripping EXIF.
        card["upload_sha256"] = digest
    # Dated photos used to use their calendar day for both identity and
    # grouping. Keep those stable citation IDs without treating days as outings.
    lineage = dict(card, event="V"+_token(key, "image-day|"+day)) if day and not event else card
    base = stable_id(lineage,key)
    # A second occurrence can carry distinct time or place evidence even
    # when the action and day agree. Keep the historical ID for the original.
    signature = _token(key, digest, image_details(row))
    first = occurrences.setdefault(base, signature)
    card["stable_id"] = base if signature == first else "E"+_token(key,base,signature)
    return card, dict(file=alias, created=day or "", kind=row["kind"])


def image_details(row):
    fields = ("created", "pixels", "favourite", "venue", "venue_category", "venue_distance_m",
              "nearby", "neighbourhood", "city", "region", "country", "latitude", "longitude",
              "horizontal_accuracy_m", "time_zone")
    return dict(kind=row["kind"], metadata={k: row[k] for k in fields if row.get(k) is not None})


def stable_id(card, key):
    return "E" + _token(key, card.get("image_sha256") or card["id"],
                        card["action"], card["date"], card["event"])


def _photo_inventory(photos, receipt, owner, *, internal):
    if photos.is_symlink():
        raise ValueError("Expected an owner-specific image directory")
    raw = _bytes(photos/"manifest.json")
    from private_storage import expand_manifest
    manifest = json.loads(expand_manifest(raw, lambda name: _bytes(photos/name)))
    _owner(manifest, owner, required=receipt is None)
    if not _active(manifest) or not isinstance(manifest["photos"], list):
        raise ValueError("Invalid photo inventory")
    if receipt is not None:
        _owner(receipt, owner)
        if not _active(receipt) or receipt["manifest_sha256"] != sha256(raw).hexdigest():
            raise ValueError("Photo manifest does not match the verified export")
    rows = visible_photos(manifest, internal=internal)
    # Aggregate labels and albums cannot be attributed to particular files.
    photo_scope = None
    if manifest.get("selection") in (PILOT_PHOTO_POLICY, LEGACY_PHOTO_POLICY):
        files = sorted(row["file"] for row in rows)
        photo_scope = sha256("\n".join(files).encode()).hexdigest()
    return rows, bool(rows) and len(rows) == len(manifest["photos"]), photo_scope


def _images(root, photos, receipt, owner, key, full_context, *, rows, internal=False, ocr_cache=None):
    cards, staged, seen, occurrences = [], [], set(), {}
    missing = set(receipt.get("missing", ())) if receipt else set()
    places = defaultdict(list)
    with TemporaryDirectory(dir=root) as tmp:
        scratch = Path(tmp)
        (scratch/"jpg").mkdir()
        for row in rows:
            _owner(row, owner, required=receipt is None)
            if not _active(row) or not _active(_extra(row)):
                continue
            name = row["file"]
            if not re.fullmatch(r"[0-9a-f]{32}\.jpg", name) or name in seen:
                raise ValueError("Invalid or duplicate image filename")
            seen.add(name)
            if name in missing:
                if not internal or name in receipt["files"] or (photos/name).exists():
                    raise ValueError("Inconsistent missing image")
                continue
            expected = receipt["files"].get(name) if receipt is not None else row["sha256"]
            if not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected):
                raise ValueError("Image is not listed in the verified export")
            data = _bytes(photos/name)
            if sha256(data).hexdigest() != expected:
                raise ValueError("Image does not match the verified export")
            i = len(cards) + 1
            card, item = stage_image(scratch, i, row, data, key, internal=internal,occurrences=occurrences)
            staged.append(item)
            if internal:
                places[1+(i-1)//25].append([card["id"], image_details(row)])
            elif full_context and row["kind"] == "captured":
                fields = ("venue", "venue_category", "neighbourhood", "city", "region", "country")
                names = {k: text(row[k])[:120] for k in fields
                         if isinstance(row.get(k), str) and text(row[k])}
                if names:
                    places[1+(i-1)//25].append([f"P{i:04d}", "Device place estimate, not proof of attendance: " + _json(names)])
            cards.append(card)
        if staged:
            if internal:
                from incremental_ocr import packet_reader
                readings = {}
                with packet_reader(scratch, key, ocr_cache, _scan_images) as scan:
                    for start in range(0, len(staged), 25):
                        readings.update(scan(staged[start:start+25], cards[start:start+25]))
                # The current reader sees each original with its own OCR and
                # device context. Retain the JSON batches for inventory checks.
                (root/"vision"/"images").mkdir(parents=True, mode=0o700)
                for notes in places.values():
                    for code, entry in notes:
                        image = staged[int(code[1:])-1]["file"]
                        entry["image"] = f"images/{code}.jpg"
                        (scratch/"jpg"/image).rename(root/"vision"/entry["image"])
                        entry["ocr"] = readings.get(image)
                        cards[int(code[1:])-1]["ocr_scanned"] = image in readings
            else:
                # Historical source receipts require both contact sheets and originals.
                from standalone_photo_packets import prepare as sheets
                document(scratch/"jpg"/"manifest.json", {"photos": staged})
                sheets(scratch, None)
                shutil.copytree(scratch/"vision", root/"vision")
            # Bind text, metadata and the full-size image to a single evidence ID.
            for sheet, notes in places.items():
                (root/"vision"/f"sheet-{sheet:02d}.json").write_text(_json(notes), encoding="utf-8")
    return cards


def prepare(*, owner_id, snapshot, consent, key, sources=None, output, connections=None,
            photos=None, photo_receipt=None, full_context=None, ocr_cache: Path | None = None,
            incremental=True):
    """Prepare a new run. The worker may reuse private local OCR outside the checkout."""
    owner = UUID(owner_id)
    consent_bytes = _bytes(consent)
    grant = json.loads(consent_bytes)
    automatic = sources is None
    selected = None if automatic else set(sources)
    _validate_scope(owner, grant, selected)
    internal = grant["schema"] == IMPORT_SCHEMA
    if full_context is None:
        full_context = internal
    if type(full_context) is not bool:
        raise ValueError("Expected an explicit Boolean context option")
    snapshot_bytes = _bytes(snapshot)
    data = json.loads(snapshot_bytes)
    links = json.loads(_bytes(connections)) if connections else data["connections"]
    if automatic:
        selected = {c["source"] for c in links}
    _authorize(owner, grant, selected, data, links)
    if (automatic or internal) and "photos" in selected and not photos:
        photos = snapshot.parent / "photos"
        photo_receipt = snapshot.parent / "photo-receipt.json"
    if (photos and "photos" not in selected) or (photo_receipt and not photos):
        raise ValueError("Image export needs an explicitly selected photos connection")
    at = data.get("at") or data["captured_at"]
    _utc(at)
    secret = _bytes(key)
    if len(secret) < 16:
        raise ValueError("Expected a private key of at least 16 bytes")
    scoped = hmac.digest(secret, owner.bytes, "sha256")
    if photos:
        receipt = json.loads(_bytes(photo_receipt)) if photo_receipt else None
        photo_rows, allow_summaries, photo_scope = _photo_inventory(photos, receipt, owner, internal=internal)
        if receipt and receipt.get("missing"):
            visible = {r["file"] for r in photo_rows}
            receipt = dict(receipt, missing=[name for name in receipt["missing"] if name in visible])
        if not allow_summaries or photo_scope is not None:
            data = dict(data, records=[r for r in data["records"] if r["source"] != "photos" or
                                       (allow_summaries and _extra(r).get("photo_inventory") == photo_scope)])
    rows, personality = _records(data, owner, selected, scoped, at, full_context, internal=internal)
    root = output.absolute()
    root.mkdir(mode=0o700)
    previous = os.umask(0o077)
    try:
        cards, seen = [], set()
        projected_duplicates = 0
        for row in rows:
            card = {k:row[k] for k in ("source", "action", "date", "event", "context")}
            if card["source"] in {"apple_music", "music_library"}:
                # Bind recording identity to the sealed evidence, outside model text.
                card.update({k: row[k] for k in ("isrc", "catalog_id", "music") if k in row})
            # Preserve individual observations about a shared episode without exposing local IDs.
            card["id"] = "T" + _token(scoped, row if "observation" in row else card)
            if card["id"] in seen:
                projected_duplicates += 1
                continue
            seen.add(card["id"])
            if "music_activity" in row:
                # Bind the typed activity to this inventory without renumbering
                # an existing track, rating or mirrored library membership.
                card["music_activity"] = row["music_activity"]
            cards.append(card)
        # The older standalone export has a fixed file contract. The worker
        # uses only the authenticated inventory and never writes source packets.
        if not internal:
            parts = defaultdict(list)
            for card in cards:
                fields = ("id", "source", "action", "date", "context")
                parts[_part(card)].append(_json([card[k] for k in fields]))
            (root/"text").mkdir()
            for group in TEXT.values():
                for part in group:
                    document(root/"text"/(part+".txt"), "\n".join(parts[part]))
        if photos:
            cards.extend(_images(root, photos, receipt, owner, scoped, full_context, rows=photo_rows, internal=internal,
                                 ocr_cache=ocr_cache))
        (root/"vision").mkdir(exist_ok=True)
        if not cards:
            raise ValueError("No eligible evidence for this run")
        for card in cards:
            if not card.get("photo"):
                card["stable_id"] = stable_id(card, scoped)
        document(root/"evidence.json", cards)
        inputs = {str(p.relative_to(root)):sha(p) for folder in ("text", "vision")
                  for p in sorted((root/folder).rglob("*")) if p.is_file()}
        counts = Counter(c["source"] for c in cards)
        # Keep connection selection and its digest bound to the storage key.
        labels = {"chatgpt": personality["provider"]} if personality else {}
        sources = sorted(labels.get(s, s) for s in selected)
        proof = dict(schema=SCHEMA, snapshot=at, model=MODEL, sources=sources,
                     cards_by_source={s: counts[s] for s in sources},
                     cards=sha(root/"evidence.json"), inputs=inputs, full_context=full_context,
                     consent_sha256=sha256(consent_bytes).hexdigest(),
                     source_seal=hmac.new(scoped, _json([sha256(snapshot_bytes).hexdigest(),
                                         sha256(consent_bytes).hexdigest(), links, inputs]).encode(), sha256).hexdigest())
        if internal:
            frames = [c for c in cards if c.get("photo")]
            proof["image_review"] = dict(uploaded=len(frames),
                                         missing=len(receipt.get("missing", [])) if photos and receipt else 0,
                                         ocr_scanned=sum(c["ocr_scanned"] for c in frames))
            proof["records_by_source"] = dict(Counter(
                labels.get(r["source"], r["source"]) for r in data["records"] if r["source"] in selected))
            if "health" in selected:
                proof["health_records_by_type"] = dict(Counter(
                    r.get("data_type") or "untyped" for r in data["records"] if r["source"] == "health"))
            if "twitter" in selected:
                proof["records_by_source"]["twitter"] = sum(len(p["items"]) for p in data.get("archives", []))
            # All internal entry points share the same signed reader contract.
            # The legacy incremental keyword can no longer select an old proof.
            proof["review_mode"] = DIRECT
            proof["projected_duplicate_count"] = projected_duplicates
            proof["screening"] = screening(root, {c["id"]: c for c in cards})
            if personality:
                # Only the local operator can associate this exact prepared run with its owner.
                if data.get("superseded_preset_version"):
                    proof["superseded_preset_version"] = data["superseded_preset_version"]
                proof["personality_provider"] = personality["provider"]
                proof["chatgpt_import_id"] = personality["extra"]["import_id"]
                proof["chatgpt_detail_sha256"] = sha256(personality["detail"].encode()).hexdigest()
                proof["connection_digest"] = sha256(_json(sorted(
                    (c["source"], c.get("last_distilled_at")) for c in links if c["source"] in selected
                )).encode()).hexdigest()
                proof["chatgpt_binding"] = hmac.new(scoped, _json(proof).encode(), sha256).hexdigest()
        document(root/"proof.json", proof)
        source_index(root)
        return proof
    except BaseException:
        shutil.rmtree(root)
        raise
    finally:
        os.umask(previous)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-id", required=True)
    parser.add_argument("--full-context", action="store_true", default=None,
                        help="Include eligible scheduled entries and device place names on camera captures")
    parser.add_argument("--source", dest="sources", action="append", choices=sorted(SUPPORTED))
    for name in ("snapshot", "consent", "key", "output", "connections", "photos", "photo-receipt"):
        parser.add_argument("--"+name, type=Path, required=name in {"snapshot", "consent", "key", "output"})
    try:
        proof = prepare(**vars(parser.parse_args()))
    except (ValueError, KeyError, OSError, TypeError, AttributeError, ImportError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Cannot prepare internal recall ({type(exc).__name__}). Check the verified export and local dependencies.\n")
    print("Prepared private observation inventory.", len(proof["inputs"]), "sealed files.")
    print("Evidence cards by source", json.dumps(proof["cards_by_source"], sort_keys=True))
    if "image_review" in proof:
        print("Image coverage", json.dumps(proof["image_review"], sort_keys=True))


if __name__ == "__main__":
    main()
