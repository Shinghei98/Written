"""Deterministic screening of already authorized, sealed recall cards."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re

from .sol_pipeline import _json
from .sol_standalone import timestamp


@dataclass(frozen=True)
class ScreenPlan:
    aliases: dict[str, str]  # redundant card ID -> retained card ID
    skipped: dict[str, str]  # card ID -> non-personal reason code


def _skip_reason(card: dict) -> str | None:
    """Match only empty text or known, subjectless projections from preparation."""
    context = card["context"].strip()
    if not context:
        return "empty-text"
    source, action = card["source"], card["action"]
    if source == "apple_music":
        if action == "Account status" and context == "Music subscription":
            return "account-status"
        if (action in {"Rating", "Explicit like"} and not card.get("event") and not card.get("date")
                and re.fullmatch(r"Item unavailable(?: · (?:liked|disliked))?(?: · value=-?[01])?", context)):
            return "unidentified-rating"
    if (source == "photos" and action == "Library summary"
            and re.fullmatch(r"Photo library(?: · (?:count|photos|analysed)=[0-9]+)*", context)):
        return "library-counts"
    if (source == "twitter" and action in {"likes", "bookmarks"}
            and context in {"Language=und", "Language=zxx"}):
        return "no-post-content"
    return None


def screen(index: dict[str, dict], photo_details: dict[str, dict] | None = None) -> ScreenPlan:
    """Plan model inputs without changing the inventory or counting events.

    Pass source_index cards before any generated observations, and the per-ID
    entries from the sealed sheet JSON. Without a verified image digest and
    accompanying details, keep each frame. Missing OCR is never a skip reason.
    Aliases denote identical inputs, not evidence of additional occasions.
    """
    # One projection may identify the subject of an otherwise empty action,
    # e.g. a bookmark and a like for the same post. Preserve both actions.
    reasons = {key: reason for key, card in index.items()
               if not card.get("photo") and (reason := _skip_reason(card))}
    linked = {card["event"] for key, card in index.items()
              if key not in reasons and card.get("event")}
    aliases, skipped, retained = {}, {}, {}
    # Keep the earliest numeric frame even across width changes (P9999,
    # P10000). A later page must never replace an already reviewed original.
    def order(key):
        return (0, int(key[1:])) if key.startswith("P") and key[1:].isdecimal() else (1, key)

    for key in sorted(index, key=order):
        card = index[key]
        scan = None
        if card.get("photo"):
            detail = (photo_details or {}).get(key)
            if (not detail or detail.get("image") != f"images/{key}.jpg"
                    or not detail.get("kind") or not isinstance(detail.get("metadata"), dict)
                    or "ocr" not in detail or not re.fullmatch(r"[0-9a-f]{64}", card.get("image_sha256") or "")
                    or ("upload_sha256" in card and not re.fullmatch(r"[0-9a-f]{64}", card["upload_sha256"] or ""))):
                continue
            scan = {k: v for k, v in detail.items() if k != "image"}
        elif key in reasons and card.get("event") not in linked:
            skipped[key] = reasons[key]
            continue

        # Ignore only per-record identifiers. Preserve source, date, action,
        # event, exact wording, and any additional fields from preparation.
        payload = {k: v for k, v in card.items() if k not in {"id", "stable_id"}}
        original = retained.setdefault(_json([payload, scan]), key)
        if original != key:
            aliases[key] = original
    return ScreenPlan(aliases, skipped)


def _track_fields(card: dict) -> dict | None:
    """Recognize only the library-song projection in sol_standalone.prepare_account."""
    head, fields = [], {}
    context = card["context"]
    if "music" in card:
        # Use the sealed title and artist even if the display line combines
        # repeated words or a credit contains a literal separator.
        head = [card["music"]["title"], card["music"]["artist"]]
        prefix = " · ".join(dict.fromkeys(head)) + " · "
        if not all(head) or not context.startswith(prefix):
            return None
        context = context[len(prefix):]
    for part in context.split(" · "):
        name, sep, value = part.partition("=")
        if not sep and not fields and part.strip():
            head.append(part)
            continue
        # The device and account use different names for the same addition.
        if name == "date_added":
            name = "added"
        if (name not in {"album", "composer", "genre", "genres", "released", "plays", "skips",
                         "last_played", "added", "resource_type"} or name in fields or not value.strip()):
            return None
        if name in {"added", "last_played"}:
            when = timestamp(value)
            if when is None:
                return None
            # The phone stores a day. If both have an exact instant it must agree too.
            if len(value) > 10:
                fields[name + "_instant"] = when
            value = when.date().isoformat()
        fields[name] = value
    # Apple Music sometimes also includes a bare album name as detail.
    if "album" not in fields or len(head) not in (2, 3) or (len(head) == 3 and head[2] != fields["album"]):
        return None
    fields["title"], fields["artist"] = head[:2]
    # Missing provider IDs are common on device copies. Conflicting IDs
    # identify different recordings even when the printed credits coincide.
    fields.update({k: card[k] for k in ("isrc", "catalog_id") if card.get(k)})
    observed = fields.get("last_played") or fields.get("added")
    if observed and card.get("date") is not None and observed != card["date"]:
        return None
    if day := card.get("date") or observed:
        fields["date"] = day
    return fields


def music_mirrors(index: dict[str, dict], excluded: set[str]) -> dict[str, str]:
    """Pair account and device library holdings for one track, never listening events."""
    groups = defaultdict(list)
    for key, card in index.items():
        event = card.get("event")
        if (key not in excluded and card["source"] in {"apple_music", "music_library"}
                and card["action"] == "Library track" and isinstance(event, str) and event.strip()):
            groups[event].append(key)

    mirrors = {}
    for keys in groups.values():
        # The event is based on title and artist. Multiple editions can share it.
        # Check cardinality before parsing so an incomplete edition still counts.
        pair = {index[k]["source"]: k for k in keys}
        if len(keys) != 2 or len(pair) != 2:
            continue
        account, device = pair["apple_music"], pair["music_library"]
        left, right = _track_fields(index[account]), _track_fields(index[device])
        if left and right and all(left[k] == right[k] for k in left.keys() & right.keys()):
            mirrors[account] = device
    return mirrors
