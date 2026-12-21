"""Project the authorized, screened inventory into the global reader's local namespace."""
from __future__ import annotations

from .sol_standalone import text


_PHOTO_FIELDS = ("created", "time_zone", "venue", "venue_category", "neighbourhood",
                 "city", "region", "country")
_CREDITS = ("title", "artist", "composer", "album", "genre", "resource_type", "value")
_ACTIVITY = ("plays", "skips", "stars", "rating", "added", "date_added", "last_played", "released")


def needs_observation(card):
    """Only unstructured reports need extraction among the text sources."""
    return (card["source"] in {"chatgpt", "claude", "gemini"}
            and card["action"] == "Unverified AI interpretation")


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
    if card.get("photo"):
        return photo_context(card)
    if needs_observation(card):
        # Only verified excerpts travel onward. The complete unverified report
        # and the exact source-to-excerpt binding remain in the local inventory.
        note = card.get("observation")
        if not isinstance(note, str) or not note.strip() or note.strip().casefold() == "unresolved":
            raise ValueError("Missing report observation")
        return note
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
    """One row per admitted action. Cite its 1-based position, never an owner ID."""
    groups = {}
    return [[n, c["source"], c["action"], c["date"], _context(c),
             groups.setdefault(c["event"], len(groups) + 1) if c.get("event") else None]
            for n, c in enumerate(cards, 1)]
