"""Project the authorized, screened inventory into the global reader's local namespace."""
from __future__ import annotations

from collections import Counter, defaultdict
import re

from .sol_pipeline import _json
from .sol_standalone import text


_PHOTO_FIELDS = ("created", "time_zone", "venue", "venue_category", "neighbourhood",
                 "city", "region", "country")
_NAMES = ("title", "artist", "composer", "album", "genre")
_CREDITS = (*_NAMES, "resource_type", "value")
_DATES = ("date", "added", "date_added", "last_played", "released")
_ACTIVITY = ("plays", "skips", "stars", "rating", "added", "date_added", "last_played", "released")

# The private Origin reader compares this field separately. Keep the value in
# the sealed source record but out of both claims and their grounding text.
HOMETOWN_FIELD = re.compile(
    r"(?:\*\*)?\bhometown\s*:\s*(?:\*\*)?\s*\[\s*([^\[\]|]{1,64}?)\s*\|\s*([a-z]{2})\s*\|\s*(stated|educated guess)\s*\](?:\*\*)?",
    re.I)


def _line(value):
    """Minimize free text added after preparation, including locally scanned labels."""
    return text(value) if isinstance(value, str) else ""


def ocr_lines(scan):
    """None means unavailable. An empty list means no usable text."""
    lines = scan["ocr"]
    return None if lines is None else [v for line in lines if (v := _line(line))]


def photo_context(card):
    """Join literal pixel observations with their own OCR and permitted location fields."""
    scan = card["scan"]
    raw = scan["metadata"]
    # Only named location estimates. Keep distance and alternatives so an
    # uncertain match cannot look like a single, definitive venue.
    metadata = {k: v for k in _PHOTO_FIELDS if (v := _line(raw.get(k)))}
    if type(raw.get("favourite")) is bool:
        metadata["favourite"] = raw["favourite"]
    if type(raw.get("venue_distance_m")) in (int, float):
        metadata["venue_distance_m"] = raw["venue_distance_m"]
    if isinstance(raw.get("nearby"), list):
        metadata["nearby"] = [v for place in raw["nearby"] if (v := _line(place))]
    value = card["context"]
    return dict(observation=None if value == "unresolved" else _line(value),
                kind=scan["kind"], metadata=metadata, ocr=ocr_lines(scan))


def has_photo_facts(card):
    if not card.get("scan"):
        return False
    visible = photo_context(card)
    places = {"nearby", "venue", "neighbourhood", "city", "region", "country"}
    return bool(visible["ocr"] or any(visible["metadata"].get(k) for k in places))


def _music(card):
    # Credits are typed at import. A missing artist stays missing, even if
    # the display line contains a composer, a soundtrack or a playlist name.
    fields = card["music"]
    facts = {k: fields[k] for k in _CREDITS if fields.get(k)}
    activity = card.get("music_activity", {})
    facts.update({k: activity[k] for k in _ACTIVITY if k in activity})
    if other := card.get("mirror"):
        # A mirrored entry is a second description of this same observation.
        extra = {k: v for k, v in _music(other).items() if v != facts.get(k)}
        if other["date"] and other["date"] != card["date"]:
            extra["date"] = other["date"]
        facts["same_entry"] = dict(source=other["source"], **extra)
    return facts


def _context(card):
    if card.get("action") == "Unverified AI interpretation":
        return HOMETOWN_FIELD.sub("", card["context"]).strip()
    if card.get("photo"):
        return photo_context(card)
    if card.get("music") and (not card.get("mirror") or card["mirror"].get("music")):
        return _music(card)
    return card["context"]


def grounding_text(card):
    """Use the actual visible values, never a field name or an uncited row, to resolve names."""
    def values(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, (dict, list)):
            for part in (v.values() if isinstance(v, dict) else v):
                yield from values(part)
    return "\n".join(values(_context(card)))


def rows(cards):
    """Number actions before arranging them. Never expose an owner ID."""
    groups = {}
    return [[n, c["source"], c["action"], c["date"], _context(c),
             groups.setdefault(c["event"], len(groups) + 1) if c.get("event") else None]
            for n, c in enumerate(cards, 1)]


def _facets(row):
    """Navigation cues, derived only from fields already visible to the investigator."""
    _, source, action, _, context, _ = row
    if isinstance(context, dict):
        if source == "photos":
            if city := context.get("metadata", {}).get("city"):
                yield "city hint", city
        else:
            for field in ("composer", "artist", "album"):
                for record in (context, context.get("same_entry", {})):
                    if value := record.get(field):
                        yield field, value
    elif source == "youtube":
        # Empty fields can be absent in older imports, so this is a hint only.
        parts = context.split(" · ", 2)
        slot = 0 if action == "Subscribed" else 1
        if slot < len(parts) and "=" not in parts[slot]:
            yield "channel hint", parts[slot]
    elif source.endswith("_calendar") or source == "amazon":
        for part in context.split(" · ")[1:]:
            field, _, value = part.partition("=")
            if value and field in ("Place", "brand", "category", "asin"):
                yield field + " hint", value


def packet(cards):
    """Group the full ledger for reading, independently of its citation numbering."""
    blocks, references = defaultdict(list), defaultdict(list)
    labels, facets, plays = {}, {}, defaultdict(dict)
    for row in rows(cards):
        n, _, _, _, context, event = row
        # Never merge nulls. Keep each identified order, outing or episode together.
        blocks[event if event is not None else -n].append(row)
        facets[n] = []
        for role, label in _facets(row):
            key = role, label.casefold()
            if key in facets[n]:
                continue
            labels.setdefault(key, label)
            references[key].append(n)
            facets[n].append(key)
            if role in ("artist", "composer") and event is not None:
                # A track's cumulative count can recur on several actions.
                count = context.get("plays")
                if type(count) is int and count >= 0:
                    plays[key][event] = max(plays[key].get(event, 0), count)

    def position(block):
        n, source, _, date, _, _ = block[0]
        if source in ("apple_music", "music_library", "youtube"):
            # Choose one shelf for a block. All other shared credits remain indexed.
            keys = (k for row in block for k in facets[row[0]] if len(references[k]) > 1)
            anchor = max(keys, key=lambda k: len(references[k]), default=())
            return "youtube" if source == "youtube" else "music", anchor, date or "", n
        # Interleave the calendars and camera roll by date. Proximity does not
        # establish a common event or a confirmed visit.
        timeline = source.endswith("_calendar") or source == "photos"
        return "timeline" if timeline else source, (), date or "", n

    directory = []
    for key, ids in references.items():
        if len(ids) > 1:
            entry = [key[0], labels[key], ids]
            if key in plays:
                entry.append(sum(plays[key].values()))
            directory.append(entry)
    return dict(by_field=directory,
                evidence=[row for block in sorted(blocks.values(), key=position) for row in block])


def _music_action(row):
    """Factor out repeated column metadata without changing an action's own facts."""
    number, source, action, date, context, _ = row
    header = dict(source=source, action=action)
    fields = dict(id=number, **context)
    if "resource_type" in fields:
        header["resource_type"] = fields.pop("resource_type")
    if "same_entry" in fields and fields["same_entry"].keys() <= {"source", "resource_type"}:
        header["same_entry"] = fields.pop("same_entry")
    if date is not None:
        date_field = next((k for k in _DATES if fields.get(k) == date), None)
        if date_field:
            header["date_from"] = date_field
        else:
            fields["date"] = date
    return header, fields


def _music_group(rows):
    actions = [_music_action(row) for row in rows]
    shared = {"event": rows[0][5]}
    for key, value in list(actions[0][1].items()):
        if key != "id" and all(key in f and f[key] == value for _, f in actions[1:]):
            shared[key] = value
            for _, fields in actions:
                del fields[key]
    return actions, shared


def compact_music(ledger):
    """Change only the global prompt. Keep the numbered ledger for grounding and receipts."""
    groups, evidence = defaultdict(list), []
    for row in ledger["evidence"]:
        n, source, _, _, facts, event = row
        if source not in ("apple_music", "music_library") or not isinstance(facts, dict):
            evidence.append(row)
            continue
        # Never infer identity from a title or transfer credits across editions.
        title = facts.get("title")
        key = (event if event and title else -n, title, facts.get("artist"), facts.get("album"))
        groups[key].append(row)
    if not groups:
        return ledger

    records = [_music_group(rows) for rows in groups.values()]
    counts = Counter()

    def count_names(fields):
        counts.update(fields[k] for k in _NAMES if k in fields)
        if "same_entry" in fields:
            count_names(fields["same_entry"])

    for actions, shared in records:
        count_names(shared)
        for _, fields in actions:
            count_names(fields)
    # Keep one-off names inline. Place repeated credits next to their existing
    # navigation entries, preserving spelling, row references and play totals.
    counts.update(label for role, label, *_ in ledger["by_field"] if role in _NAMES and label in counts)
    refs = {name: i for i, name in enumerate((k for k, n in counts.items() if n > 1), 1)}
    names = {str(i): [name] for name, i in refs.items()}
    index = []
    for entry in ledger["by_field"]:
        role, label, *tail = entry
        if role in _NAMES and label in refs:
            names[str(refs[label])].append([role, *tail])
        else:
            index.append(entry)

    def encode(key, value):
        if key in _NAMES:
            return refs.get(value, value)
        if key == "same_entry":
            return {k: encode(k, v) for k, v in value.items()}
        if key in _DATES and isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return int(value.replace("-", ""))
        return value

    tables = {}
    for actions, shared in records:
        columns = [dict(header, fields=list(fields)) for header, fields in actions] + list(shared)
        row = [[encode(k, v) for k, v in fields.items()] for _, fields in actions]
        row.extend(encode(k, v) for k, v in shared.items())
        table = tables.setdefault(_json(columns), dict(columns=columns, rows=[]))
        table["rows"].append(row)
    return dict(ledger, evidence=evidence, by_field=index, music=dict(names=names, tables=list(tables.values())))
