"""Translate a student lease into screened breadth-v1 stages.

Only a fresh, owner-authorized source lease can supply a source. A separate
profile lease rebuilds all eligible stages from its current snapshot. No
private pairing, desktop state, model conclusions or prior votes are inputs.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory
from uuid import UUID

import anchor_observations
import anchor_review
import automatic_evidence as filters
import calendar_places
import discovery_inputs as fields
import engine
import prepare_internal_recall as prep
import profile_job
import sol_observations
import vision
from portfolio_review import check, digest, safe
from written_ontology import observation_rows
from written_ontology.v1.diagnosticity import cancelled


@lru_cache(maxsize=1)
def _vocabulary():
    # The worker image provides the public dictionary. Never read an account
    # or a model result to decide which words are eligible for disclosure.
    words = Path(__file__).with_name("public-words.txt")
    if words.is_file():
        entries = words.read_text(encoding="utf-8").splitlines()
        names = [w for w in entries if w != w.lower()]
    elif sys.platform == "darwin":
        entries = Path("/usr/share/dict/web2").read_text().splitlines()
        names = Path("/usr/share/dict/propernames").read_text().splitlines()
    else:
        raise ValueError("Missing public vocabulary")
    check(entries and names)
    vocab = filters.Vocabulary(entries, names, ())
    vocab.names = {w.casefold() for w in names}
    return vocab


@lru_cache(maxsize=1)
def _cities():
    from geonamescache import GeonamesCache
    geo = GeonamesCache()
    return calendar_places.CityIndex(geo.get_cities().values(), geo.get_countries().values())


def _check_job(data, guard, *, source):
    check(data["pipeline"] == anchor_review.SOL_PIPELINE
          and data["sol_policy"] == anchor_review.SOL_POLICY
          and (data.get("kind") == "source" if source else
               data.get("kind") in (None,"profile","global") and "source" not in data))
    owner = UUID(data["owner"])
    check(owner.int and str(owner) == data["owner"] and UUID(data["import"]).int
          and anchor_review.swipe_receipts._hash(data["revision"]) and guard() is True)
    return owner


def _stage(name, cards):
    result = dict(id=name, name=name.replace("_", " ").title(), cards=sorted(cards, key=lambda c:c["id"]))
    if cards:
        engine.validate(result)
    return result


def _namespace(owner, name):
    # Stable local joins for one owner. A schedule mirror on two calendars
    # is still a single event. Row IDs also include the importing source.
    # The ticket, revision and consent remain the only authorization.
    if name in prep.CALENDARS:
        name = "calendar"
    return sha256(b"student-observations-v1\0"+owner.bytes+b"\0"+name.encode()).digest()


def _typed(data, owner, source, now):
    link = data["connection"]
    prep._check_connections(owner, {source}, [link])
    at = link.get("last_distilled_at") or link["connected_at"]
    check(prep._utc(at) <= prep._utc(now))
    records = []
    for row in data["records"]:
        # summary_distilled_records contains the latest version of EACH item.
        # An unchanged item retains an older change timestamp (migration 0006).
        # Validate its temporal bounds before using this pinned summary as one
        # generation. Do not turn the per-item update time into an observation.
        if row.get("distilled_at"):
            instant = prep._utc(row["distilled_at"])
            check(instant <= prep._utc(at) and (not link.get("connected_at")
                  or instant >= prep._utc(link["connected_at"])))
        record = {k:v for k,v in row.items() if k != "distilled_at"}
        if record.get("extra") is None:
            record["extra"] = {}
        records.append(record)
    snapshot = dict(table="summary_distilled_records", at=at, owner_id=str(owner),
                    connections=[{k:v for k,v in link.items() if k != "last_distilled_at"}],
                    records=records)
    city = None
    if source == "location":
        place = next((r for r in records if r["item_id"] == "current"), None)
        if place:
            city = _cities().selected(place["extra"]) or None
    return anchor_observations.project(source, owner, snapshot, approved_city=city)


def _terms(text, vocab):
    return " ".join(sorted(set(vocab.tokens(text)[:12])))


_IDENTIFIER = re.compile(r"\b(?:[a-f0-9]{32,}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\b", re.I)


def _catalogue_records(rows):
    """Bind public titles to their typed fields before the shared importer
    joins columns. Missing titles must never promote detail, a playlist
    owner's name or arbitrary provider metadata into a public title.
    """
    for row in rows:
        source, kind = row["source"], row["data_type"]
        check("payload" not in row)
        if source in {"steam","duolingo","youtube"} | prep.RETAIL and kind not in {"pet", "profile"}:
            title = _IDENTIFIER.sub("", prep.text(row.get("name"))).strip()
            # Only liked videos supply a channel. Playlist creators can be
            # the playlist owner, and subscriptions already name the channel.
            if source == "youtube" and kind == "liked_video":
                typed = {0:(title, _IDENTIFIER.sub("", prep.text(row.get("creator"))).strip())}
                title = fields._public(dict(id=0, source=source), typed, filters._PRIVATE).get("context")
            title = title.replace(" · ", " • ") if title else fields.WITHHELD
            row = dict(row, name=title, creator="", detail="")
        yield row


def _personality(rows, owner):
    # Assistant statements, including V4 arrays, are one indirect source.
    # Avoid copying first-person prose, identifiers or a pasted transcript.
    vocab = _vocabulary()
    provider, = {row["source"] for row in rows}
    check(provider in prep.PERSONALITY_PROVIDERS)
    body = ". ".join(observation_rows.HOMETOWN_FIELD.sub("", row["context"])
                     for row in rows)
    terms = " ".join(sorted(vocab.indirect(body)))
    if len(terms) > 500:
        terms = terms[:501].rsplit(" ", 1)[0]
    return [dict(id=digest([str(owner),provider,terms]), source=provider, date=None, event=None,
                 action="Unverified AI interpretation", context=terms or fields.WITHHELD)]


def _travel(source, originals):
    screened = [sol_observations._card(r, dict(context=fields.WITHHELD)) for r in originals
                if sol_observations.known_action(r)]
    # Only resolve cities in structured terminals and address suffixes.
    # Without an approved attraction catalogue never guess a place from a name.
    rows = calendar_places.travel_cards(source, screened, originals, _cities(), public_places=lambda _:())
    return {r["id"]:r["context"] for r in rows}


def _public_fields(row, vocab, travel):
    source, action = row["source"], row["action"]
    context = row["context"]
    head = context.partition(" · ")[0]
    if source in filters.MUSIC:
        music = {k:v for k,v in row.get("music",{}).items()
                 if isinstance(v,str) and not _IDENTIFIER.search(v)}
        return fields._public(dict(row, music=music), {}, filters._PRIVATE)
    if source == "steam" and action != "Account activity":
        title = fields._clean(head, filters._PRIVATE)
        observed = [v for v in context.split(" · ")[1:]
                    if re.fullmatch(r"playtime_(?:forever|2weeks)=\d{1,5}", v)]
        return dict(context=" · ".join([title, *observed]) if title else "")
    if action == "Account activity":
        return dict(context=" · ".join(v for v in context.split(" · ")
                    if re.fullmatch(r"(?:streak|total_xp|game_count|steam_level)=\d{1,5}", v)))
    if source in prep.CALENDARS:
        value = travel.get(row["id"]) or _terms(head, vocab)
        # The importer adds controlled qualifiers independently of the
        # title. Preserve uncertainty without sending calendar metadata.
        flags = {"Invitation, acceptance unknown", "Tentative",
                 "Shared calendar, participation unknown", "Recurring series; occurrence count unknown"}
        observed = sorted(flags.intersection(context.split(" · ")[1:]))
        return dict(context=" · ".join([value, *observed]) if value else "")
    if source == "twitter":
        # Following names and handles can identify someone. Only screen
        # descriptive terms from a bio or the actual public action.
        text = context.partition(" ·  · ")[2] if action == "following" else head
        return dict(context=_terms(text, vocab))
    if source == "photos":
        # Source review gets the on-device aggregate only. Full-profile
        # images are independently authorized and never inherit these labels.
        label, _ = fields._photo("unresolved", [head], vocab, filters._PRIVATE)
        count = re.search(r" · photos=(\d+)($| · )", context)
        return dict(context=f"{label} · {count[1]} photos (aggregate, may overlap)"
                    if label and count else "")
    if action in ("Playlist", "Saved pet profile"):
        return dict(context=_terms(head, vocab))
    # The remaining slots are typed media titles, subscriptions, purchases,
    # pet categories and course names. Drop free-text detail and metadata.
    return dict(context=fields._clean(head, filters._PRIVATE))


def _project(data, owner, source, now):
    group = engine.core._group(source)
    data = dict(data, records=list(_catalogue_records(data["records"])))
    if source in prep.CALENDARS:
        # An event beginning while the student answers must not change a
        # planned activity into a different observation at joint review.
        # Both tickets contain the same versioned calendar rows.
        observed = [prep._utc(r["distilled_at"]) for r in data["records"] if r.get("distilled_at")]
        if observed:
            now = max(observed).isoformat()
    rows = list(anchor_review._project(data, owner, source, now,
                                        secret=_namespace(owner, group)).values())
    if source == "chatgpt":
        check(rows)
        return _stage("combined", _personality(rows, owner))
    veto = {r["event"] for r in rows if r.get("event") and cancelled(r["action"])}
    travel = _travel(source, rows) if source in prep.CALENDARS else {}
    vocab = _vocabulary()
    cards = []
    for row in rows:
        if cancelled(row["action"]) or row.get("event") in veto:
            continue
        check(sol_observations.known_action(row))
        subset = _public_fields(row, vocab, travel)
        if not safe(subset.get("context"), 500) or _IDENTIFIER.search(json.dumps(subset)):
            subset = dict(context=fields.WITHHELD)
        card = sol_observations._card(row, subset)
        if row.get("mirror") and card.get("music"):
            other = row["mirror"]
            extra = _public_fields(other, vocab, travel)
            if (extra.get("music") and not _IDENTIFIER.search(json.dumps(extra)) and card.get("event")
                    and extra["music"]["title"] == card["music"]["title"]):
                card["mirror"] = sol_observations._card(other, extra)
        cards.append(card)
    return _stage(group, cards)


def source_stage(data, guard):
    """No provider call. The source job cannot contain an uploaded image or Personality."""
    owner = _check_job(data, guard, source=True)
    src = data["source"]
    sources = data.get("sources", [src])
    check(src in prep.SUPPORTED - {"chatgpt"} and
          (sources == [src] or (src=="apple_music" and sources == ["apple_music","music_library"])))
    check(all(r["user_id"] == str(owner) and r["source"] in sources and "payload" not in r
              for r in data["records"]))
    check(not data.get("pages") or src == "twitter")
    check(not data.get("manifest") and not data.get("versions"))
    if src == "twitter" and "connection" in data:
        link = data["connection"]
        prep._check_connections(owner, {src}, [link])
        check(all(data.get(k) == link.get(k) for k in ("last_distilled_at", "record_count")))
    check(("photo_sample" in data) == (src == "photos"))
    now = datetime.now(timezone.utc).isoformat()
    stage = (_stage(src, _typed(data, owner, src, now)) if src in anchor_observations.ACTIONS
             else _project(data, owner, src, now))
    check(guard() is True)
    return stage


def _bound_images(paths, cards):
    # Metadata stripping re-encodes the JPEG. A batch that formerly fit
    # under the upload limit can grow past the reader's base64 body cap.
    # Keep the same call allocation and resolution for the student uploads.
    from PIL import Image
    budget = (vision.anchor_reader._MAX_BODY - 65536) * 3 // 4
    sizes = {k:p.stat().st_size for k,p in paths.items()}
    if max(sizes.values()) <= 4 * 1024**2 and sum(sizes.values()) <= budget:
        return
    bound = min(4 * 1024**2, budget // len(paths))
    for card in cards:
        path = paths[card["id"]]
        if sizes[card["id"]] > bound:
            with Image.open(path) as original:
                image = original.convert("RGB")
            image.info.clear()
            for quality in (88, 80, 72, 55, 35):
                image.save(path, "JPEG", quality=quality)
                if path.stat().st_size <= bound:
                    break
            check(path.stat().st_size <= bound)
            card["image_sha256"] = sha256(path.read_bytes()).hexdigest()


def _photos(view, guard, reserve, record, parallel=None):
    owner, scratch = str(view.owner), view.scratch
    manifest = json.loads(view.inventory.manifest)
    prep._owner(manifest, view.owner, required=False)
    rows = prep.visible_photos(manifest, internal=True)
    check(prep._active(manifest) and prep._active(prep._extra(manifest))
          and len(rows) == len(manifest["photos"]) == view.inventory.photo_count)
    if not rows:
        return []
    check(guard() is True)
    view.fetch()
    secret = secrets.token_bytes(32)
    (scratch / "jpg").mkdir(mode=0o700)
    batches, occurrences = [], {}
    for start in range(0, len(rows), 25):
        check(guard() is True)
        cards, scans, paths = [], {}, {}
        for i, row in enumerate(rows[start:start+25], start+1):
            prep._owner(row, view.owner, required=False)
            check(prep._active(row) and prep._active(prep._extra(row)) and row["kind"] in prep.ACTIONS)
            raw = view.storage(view.owner, row["file"])
            # Re-encode even ICC/XMP only originals. Never send original names,
            # byte hashes, capture times, OCR strings, GPS or device fields.
            card, staged = prep.stage_image(scratch, i, row, raw, secret, internal=False, occurrences=occurrences)
            card.pop("stable_id")
            card.update(date=None)
            cards.append(card)
            scans[card["id"]] = dict(kind=row["kind"], ocr=None)
            paths[card["id"]] = scratch / "jpg" / staged["file"]
        _bound_images(paths, cards)
        batches.append(vision.Batch(cards, scans, paths, "submit", None))
    stamps = {b.binding(owner) for b in batches}
    def approve(who, stamp, mode):
        return who == owner and stamp in stamps and mode == "submit" and guard() is True
    def permit(who, stamp, row, field, text):
        return (who == owner and stamp in stamps and field == "observation"
                and row["source"] == "photos" and sol_observations._plain(text))

    projected = vision.ingest(batches, owner=owner, secret=secret, authorize=approve, permit=permit,
                              submission=vision.Submission(False, 180, 8192, reserve, record, parallel))
    # Screen observations again before the Sol handoff. Do not pass the full
    # Luna description. Only public work labels and common terms are eligible.
    vocab = _vocabulary()
    hashes = {c["id"]:c["image_sha256"] for b in batches for c in b.cards}
    notes = {r["id"]:r["context"].removeprefix("Unverified visual observation · ") for r in projected}
    labels = defaultdict(set)
    for key, note in notes.items():
        for title in fields._photo(note, [], vocab, filters._PRIVATE)[1]:
            labels[title].add(hashes[key])
    result = []
    for row in projected:
        # Allow a public work on a screen only with an explicit label on
        # distinct pixels, never on the strength of a duplicated frame.
        key = row["id"]
        corroborated = {t for t, frames in labels.items() if frames - {hashes[key]}}
        value, _ = fields._photo(notes[key], [], vocab, filters._PRIVATE, corroborated)
        result.append(dict(row, id=digest([owner, row["id"], row["event"], value]),
                           context=value or fields.WITHHELD))
    return result


def _music_stage(payload, owner, now, history):
    merged = _project(payload, owner, "apple_music", now)
    # A review of a single library can precede a second library connection.
    # A newly recognized mirror would silently replace a cited observation.
    # In this case retain the original two actions with their shared event
    # key. Only the freshly rebuilt rows can supply evidence here.
    ids = {c["id"] for item in history if item["source"] in filters.MUSIC
           for c in item["record"]["stage"]["cards"] if "mirror" not in c}
    if ids and any(c["id"] in ids or c["mirror"]["id"] in ids
                   for c in merged["cards"] if "mirror" in c):
        originals = []
        for src in payload["sources"]:
            records = [r for r in payload["records"] if r["source"] == src]
            originals.extend(_project(dict(records=records), owner, src, now)["cards"])
        return _stage("apple_music", originals)
    return merged


def full_stages(data, storage, guard, *, reserve, record, parallel=None):
    """Re-project each current student connection for the authorized joint pass.

    The supplied callbacks reserve and journal Luna usage through the same
    ticket. No text inference occurs here. Health never enters this ledger.
    """
    owner = _check_job(data, guard, source=False)
    with TemporaryDirectory(prefix="written-sol-") as tmp:
        view = profile_job.Snapshot(data, storage, Path(tmp))
        check(owner == view.owner and guard() is True)
        links = {link["source"]:link for link in view.links}
        reply, = profile_job.export._summaries(view, owner, "chatgpt")
        provider = prep._personality_provider(reply["extra"])
        check(reply["extra"]["import_id"] == data["import"])
        meta = dict(provider=provider, detail_sha256=sha256(reply["detail"].encode()).hexdigest())
        now = datetime.now(timezone.utc).isoformat()
        groups = defaultdict(list)
        for src in sorted(view.sources - {"health","photos","chatgpt"}):
            groups[engine.core._group(src)].append(src)
        result = []
        for sources in groups.values():
            src = sources[0]
            # The global lease pins the entire summary. Apply exactly the
            # same type allowlist as the source lease, even on newer clients.
            records = [row for s in sources if s != "twitter"
                       for row in view.records(owner, s, profile_job.export.record_types(s))]
            payload = dict(source=src, sources=sources, records=records)
            if src == "twitter":
                link = links[src]
                payload.update(pages=data["pages"], record_count=link["record_count"],
                               last_distilled_at=link.get("last_distilled_at"))
            if src in anchor_observations.ACTIONS:
                payload["connection"] = links[src]
                result.append(_stage(src, _typed(payload, owner, src, now)))
            elif src == "apple_music" and len(sources) > 1:
                result.append(_music_stage(payload, owner, now, data.get("sol_history", ())))
            else:
                result.append(_project(payload, owner, src, now))
        combined = _project(dict(records=[reply], personality_provider=provider), owner, "chatgpt", now)
        if view.photo_cutoff:
            result.append(_stage("photos", _photos(view, guard, reserve, record, parallel)))
        result.append(combined)
        check(guard() is True)
        return result, meta
