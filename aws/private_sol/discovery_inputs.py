"""Offline re-projection of one consented simulation. Never read a result or an image.

The archive's sealed input proof binds source rows and the existing observation
file. Only typed public fields are eligible for expansion. Prior screened rows
are mapped back to source order before adding anything, preserving their aliases.
"""
from collections import Counter, defaultdict, deque
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata
from uuid import UUID, uuid5

import automatic_evidence as filters
import engine
from portfolio_review import check, digest
import sol_observations as screening
from written_ontology.sol_standalone import text

ROOT = Path(__file__).resolve().parents[2] / "out"
SIM = ROOT / "private-sol-release/sim"
BASE = ROOT / "dual-anchors/autonomous"
WITHHELD = "Action only"

# Keep the importer's normal privacy gate. Remove incidental date codes, handles
# and URLs from public catalogue fields before testing the remainder as a unit.
_METADATA = re.compile(
    r"https?://\S+|www\.\S+|[\w.+-]*@[\w.-]+|(?<!\w)\d{1,4}[-/.年]\d{1,2}[-/.月]\d{1,4}日?"
    r"|\d{6,}|\b(?:19|20)\d{2}\b|\b\d{1,2}:\d{2}(?::\d{2})?\b", re.I)
_BLOCK = re.compile(
    r"\b(?:deleted video|private video|access code|confirmation number|credentials?|user ?id|"
    r"suicid\w*|abuse|contracept\w*|condoms?|sexual?\w*|sex|lingerie|underwear|alcohol|"
    r"covid\w*|symptoms?|first aid|nasal|sinus|obstetri\w*|weight loss|hair growth|"
    r"panties|feminine|body\s?suit|briefs?|bodycon|fishnet|sheer|bikini|pads for|thinning|"
    r"nipple|adult|creatine|disorder|antidepress\w*|post.op|sexy|period pad|rubbing alc\w*|"
    r"\d+\s+[\w .-]+\s+(?:street|st|avenue|ave|road|rd|lane|ln|blvd))\b"
    r"|sinus|裸|成人|自殺|自杀|密碼|密码|電話|收件人|地址", re.I)
_PRIVATE_SCENE = re.compile(
    r"\b(?:names?|username|handle|email|e-mail|contact|personal|account|conversation|"
    r"correspondence|badge|invitation|identity|school|pass|tickets?|"
    r"shipping|invoice|order number|direct messages?|profile|notification|"
    r"passport|street|address|letter|calendar|schedule|notes?|transcript)\b", re.I)


def _read(path, expected=None):
    check(path.is_file() and path.resolve() == path)
    raw = path.read_bytes()
    check(expected is None or sha256(raw).hexdigest() == expected, "Changed input")
    return json.loads(raw)


def _clean(value, unsafe):
    if not isinstance(value, str):
        return ""
    field = unicodedata.normalize("NFKC", value)
    field = "".join(c for c in field if unicodedata.category(c) != "Cf")
    field = screening._value(_METADATA.sub(" ", field)).strip(" ·|#")
    if (not screening._plain(field) or unsafe.search(field) or _BLOCK.search(field)
            or not any(c.isalnum() for c in field)):
        return ""
    return field


def _inputs():
    pins = _read(BASE / "manifest.private")["files"]
    marker = _read(BASE / "archive.private", pins["archive.private"])
    archive = Path(marker["path"])
    seal = _read(archive / "sealed/freeze.json")
    run = archive / "run"
    proof = _read(run / "proof.json")
    check(proof == seal["inputs"] and marker["sealed"] == seal["prediction_sha256"])
    snapshot = _read(archive / "export/snapshot.json", marker["snapshot"])
    raw = _read(run / "evidence.json", proof["cards"])
    # Use the authenticated disposition map directly. source_index would
    # additionally open every original JPEG to recompute its digest.
    plan = proof["screening"]
    index = {r["id"]: r for r in raw}
    check(len(index) == len(raw) == plan["received"])
    for copy, first in plan["mirrors"].items():
        index[first]["mirror"] = index[copy]
    omitted = set(plan["aliases"]) | set(plan["skipped"]) | set(plan["mirrors"])
    rows = [r for r in raw if r["id"] not in omitted]
    check(len(rows) == plan["retained"] == seal["evidence_count"])
    check(all(r["source"] != "user" and not (r.get("photo") and r["context"]) for r in rows))
    path = "fusion/observations.json"
    observations = _read(run / path, seal["responses"][path])
    labels = _read(BASE / "vision.private", pins["vision.private"])
    frames = [r for r in rows if r.get("photo")]
    check(observations.keys() == {r["id"] for r in frames})
    check(labels.keys() == {r["upload_sha256"] for r in frames})
    check(all(v["model"] == engine.core.LUNA and isinstance(v["observation"], str)
              for v in observations.values()))

    projection = _read(BASE.parent / "sol-interview/projection.private")
    check(projection["source"] == marker["snapshot"] and digest(projection["data"]) == projection["sha"])
    inventory, prior, _, _ = projection["data"]
    check(inventory == [dict(id=r["id"], source=r["source"]) for r in rows])
    return rows, snapshot["records"], prior, observations, labels


def _typed(rows, records):
    """Bind the named fields before projecting. Never split an untyped
    description on punctuation to guess which part might be a public credit.
    """
    actions = {("youtube", "liked_video"): "Liked video",
               ("youtube", "subscription"): "Subscribed",
               ("youtube", "playlist_item"): "Playlist addition",
               ("amazon", "purchased_product"): "Ordered"}
    queues = defaultdict(deque)
    for r in records:
        source = r["source"]
        action = actions.get((source, r.get("data_type")))
        if action:
            queues[source, action].append(r)
    fields = {}
    for row in rows:
        pair = row["source"], row["action"]
        if pair not in queues:
            continue
        check(queues[pair])
        record = queues[pair].popleft()
        title = text(record.get("name"))
        # On playlist items "creator" may be the playlist owner.
        channel = text(record.get("creator")) if row["action"] == "Liked video" else ""
        head = " · ".join(dict.fromkeys(v for v in (title, channel) if v))
        check(head and (row["context"] == head or row["context"].startswith(head + " · ")),
              "Public fields do not match the frozen action")
        fields[row["id"]] = (title, channel)
    check(not any(queues.values()))
    return fields


# Public work names may include invented words. Only extract a title in a
# media-title position. Bare names, conversational quotes and OCR stay local.
_WORK = re.compile(
    r"\b([A-Z][\w'-]+(?: (?:[A-Z][\w'-]+|of|and|the)){0,5}) "
    r"(?=(?:video |mobile |board )?(?:game|movie|film|franchise|album|series|fan art|"
    r"collectibles?|figures?|figurines?|merchandise|novels?|comics?|manga)\b)")
_QUOTED = re.compile(
    r"\b(?:app store listing|manga webpage|music player|game|album|novel|film|comic|movie|"
    r"book|series|song|soundtrack)(?: title)?(?: for| titled| called| playing)? "
    r'[“"]([^”"\n]{2,70})[”"]', re.I)
_QUOTE = re.compile(r'[“"][^”"\n]*[”"]')


def _photo(note, labels, vocab, unsafe, corroborated=()):
    stock = [" ".join(t.split("_")) for t in labels if re.fullmatch(r"[a-z_ -]{3,60}", t)]
    words = {t for t in stock if _clean(t, unsafe) and not set(t.split()) & vocab.stops}
    titles = []
    if (note != "unresolved" and not _PRIVATE_SCENE.search(note) and not _BLOCK.search(note)
            and not unsafe.search(note) and not filters._CONTACT.search(note)
            and not filters._PRIVATE.search(note) and not filters._RISK.search(note)):
        plain = _QUOTE.sub(" ", note)
        # Only common lower-case vocabulary outside quotations. Discard order,
        # punctuation and all names, including proper words used as identifiers.
        common = " ".join(re.findall(r"(?<!\w)[a-z]{3,22}(?!\w)", plain))
        words.update(t for t in vocab.tokens(common) if _clean(t, unsafe))
        candidates = []
        for value in _WORK.findall(plain):
            value = re.sub(r"^An? (?=[A-Z])", "", value)
            if (" " in value or value.isupper() or any(c.isupper() for c in value[1:])):
                candidates.append(value)
        # A screen alone cannot introduce a title. It can repeat a work
        # explicitly labeled in a distinct frame. Same-day frames stay in
        # the same activity group and never imply multiple occasions.
        candidates.extend(title for title in sorted(corroborated)
                          if re.search(r"(?<!\w)" + re.escape(title) + r" screen\b", plain))
        candidates.extend(_QUOTED.findall(note))
        for value in candidates:
            value = value.rstrip(",.;。，")
            if (value and value == _clean(value, unsafe) and not _PRIVATE_SCENE.search(value)
                    and "_" not in value and "#" not in value
                    and not any(t.lower() in vocab.names for t in value.split())
                    and value not in titles):
                titles.append(value)
    fragments = (["Work label: " + " / ".join(titles)] if titles else [])
    if words:
        fragments.append(" ".join(sorted(words)))
    result = " · ".join(fragments)
    return (result, tuple(titles)) if _clean(result, unsafe) == result else ("", ())


def _public(row, typed, unsafe):
    if row["source"] in filters.MUSIC or row["source"] == "steam":
        def permit(_, field, value):
            return value == _clean(value, unsafe)
        if row["source"] in filters.MUSIC:
            music = {k: _clean(v, unsafe) for k, v in row.get("music", {}).items()
                     if k in {"title", "album", "artist", "genre", "composer", "resource_type"}}
            row = dict(row, music=music)
        return screening._catalogue(row, permit)
    if row["id"] in typed:
        title, channel = (_clean(t, unsafe) for t in typed[row["id"]])
        value = " · ".join(dict.fromkeys(t for t in (title, channel) if t))
        if channel and not title:
            value = "Channel only: " + channel
        if value and _clean(value, unsafe) == value:
            return dict(context=value)
    return {}


def _aliases(previous, stages):
    baseline = defaultdict(list)
    for r in previous:
        baseline[engine.core._group(r["source"])].append(r)
    old = {}
    events = {}
    for stage in stages:
        src = stage["id"]
        if src in {"combined", "health", "location"}:
            continue
        for original, masked in zip(baseline[src], stage["cards"], strict=True):
            check((original["action"], original["source"]) == (masked["action"], masked["source"]))
            if src not in engine.connected._RESTRICTED:
                check(original["context"] == masked["context"])
            old[original["id"]] = masked
            if original.get("event"):
                check(events.setdefault(original["event"], masked["event"]) == masked["event"])
    return old, events


def _photo_events(rows):
    # Missing capture dates do not evidence a common event. Seed an
    # independent component per frame, while preserving actual duplicate
    # hashes and explicit event links, just as in sol_observations.project.
    frames = [dict(r, date=None, event=r.get("event") or digest(["frame", r["id"]]))
              for r in rows if r.get("photo")]
    groups = filters.components(frames)
    counts = Counter(groups.values())
    return {r["id"]: group if counts[group] > 1 else r.get("event")
            for r in rows if r.get("photo")
            for group in (groups["photos", r["id"]],)}


def build():
    """Return a deterministic simulation manifest and counts. No answers loaded."""
    import data1  # Existing private disclosure screen only. Never use its evidence loader.
    manifest = _read(SIM / "input.json")
    initial = _read(SIM / "state.json")
    check(manifest["simulation"] is True and manifest["version"] == 1 and not initial["decisions"])
    check(digest(manifest) == initial["manifest"] == initial["revision"])
    check(set(manifest) == {"stages", "simulation", "expires", "owner", "version"})
    return expand(manifest,*_inputs(),unsafe=data1.UNSAFE)


def expand(manifest,rows,records,prior,observations,labels,*,unsafe):
    """Reproject any approved input in its original order on the trusted host.

    The caller authenticates the owner, disclosures and source snapshots.
    The frozen study adapter above is only one such caller. This projection
    takes neither previous claims nor an interview transcript. The host
    must screen the final projections again when provisioning a new session.
    """
    check(callable(unsafe.search) and manifest["stages"] and
          len({s["id"] for s in manifest["stages"]})==len(manifest["stages"]))
    check(len({r["id"] for r in rows})==len(rows) and
          all(not {"answer","answers","claim","hypothesis","testimony","inference",
                   "scan","caption"}.intersection(r) for r in rows))
    manifest=deepcopy(manifest)
    old, events = _aliases(prior, manifest["stages"])
    typed = _typed(rows, records)
    namespace = UUID(manifest["owner"])
    def alias(kind, value):
        return uuid5(namespace, kind + ":" + value).hex if value else None

    frames = [dict(r, date=None) for r in rows if r.get("photo")]
    groups = _photo_events(frames)
    def words(file):
        return (Path("/usr/share/dict") / file).read_text().splitlines()
    names = words("propernames")
    vocab = filters.Vocabulary(words("web2"), names, words("connectives"))
    vocab.names = {name.lower() for name in names}
    explicit = defaultdict(set)
    for frame in frames:
        note = observations[frame["id"]]["observation"]
        _, titles = _photo(note, [], vocab, unsafe)
        for title in titles:
            explicit[title].add(frame.get("image_sha256") or frame["upload_sha256"])
    sources = defaultdict(list)
    for r in rows:
        stage = "combined" if r["source"] in engine.core.prep.PERSONALITY_PROVIDERS else engine.core._group(r["source"])
        sources[stage].append(r)
    coverage = {}
    check(set(sources) == {s["id"] for s in manifest["stages"]})
    for stage in manifest["stages"]:
        src = stage["id"]
        before = len(stage["cards"])
        titles = 0
        if src not in {"health", "location", "combined"}:
            cards = []
            for row in sources[src]:
                check(screening.known_action(row))
                base = old.get(row["id"])
                event = row.get("event")
                if row.get("photo"):
                    event = groups[row["id"]]
                card = dict(base) if base else dict(
                    id=alias("row", row["id"]), source=row["source"], action=row["action"],
                    date=None, event=events.get(event, alias("event", event)), context=WITHHELD)
                if row.get("photo"):
                    frame_hash = row.get("image_sha256") or row["upload_sha256"]
                    corroborated = {t for t, seen in explicit.items() if seen - {frame_hash}}
                    value, title = _photo(observations[row["id"]]["observation"],
                                          labels[row["upload_sha256"]], vocab, unsafe, corroborated)
                    if value:
                        prior_words = set(base["context"].split()) if base else set()
                        extra = " ".join(sorted(prior_words - set(value.split())))
                        value = (value + " " + extra).strip()
                        if _clean(value, unsafe) == value:
                            card["context"] = value
                            titles += int(bool(title))
                elif src == "photos" and row["action"].startswith("On-device aggregate"):
                    tag = row["context"].partition(" · ")[0].casefold()
                    amount = re.search(r" · photos=(\d{1,5})(?: · |$)", row["context"])
                    value, _ = _photo("unresolved", [tag], vocab, unsafe)
                    if value and amount:
                        card["context"] = f"{value} · {amount[1]} photos (aggregate, may overlap)"
                else:
                    fields = _public(row, typed, unsafe)
                    if fields:
                        card.update(fields)
                    if row.get("mirror") and "music" in fields and "mirror" not in card:
                        other = row["mirror"]
                        extra = _public(other, typed, unsafe)
                        if extra and extra["music"]["title"] == fields["music"]["title"]:
                            card["mirror"] = dict(id=alias("row", other["id"]), date=None,
                                source=other["source"], action=other["action"], event=card["event"], **extra)
                # A prior fallback or a mirrored entry can also contain a year
                # inside a public title. Recheck both before releasing credits.
                if src == "apple_music":
                    for piece in (card, card.get("mirror", {})):
                        if not piece.get("music"):
                            continue
                        music = piece["music"]
                        for key, val in list(music.items()):
                            if _METADATA.search(val):
                                clean = _clean(val, unsafe)
                                if clean:
                                    music[key] = clean
                                else:
                                    del music[key]
                        if "title" not in music:
                            if piece is card:
                                card["context"] = WITHHELD
                                card.pop("music", None)
                                card.pop("music_activity", None)
                            card.pop("mirror", None)
                            break
                        piece["context"] = music["title"]
                cards.append(card)
            stage["cards"] = cards
        engine.validate(stage)
        cards = stage["cards"]
        n = sum(c["context"] == WITHHELD for c in cards)
        coverage[src] = dict(previous=before, source_rows=len(sources[src]), rows=len(cards),
                             detail=len(cards)-n, action_only=n,
                             actions=dict(Counter(c["action"] for c in cards)),
                             details_by_action=dict(Counter(c["action"] for c in cards if c["context"] != WITHHELD)))
        if src == "photos":
            coverage[src].update(frames=len(frames), work_labels=titles,
                frame_detail=sum(c["context"] != WITHHELD for c,r in zip(cards, sources[src]) if r.get("photo")))
    ids = [c["id"] for stage in manifest["stages"] for c in stage["cards"]]
    check(len(ids) == len(set(ids)))
    return manifest, coverage
