"""Compact, citation-bound metadata for private topic review."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path

import concise_profile as cp
import concept_replay as cr


def _day(value):
    # Match profile_ranking's use of the start of a prepared range. Never
    # turn a month, year or missing timestamp into an observed day.
    if not isinstance(value, str):
        return None
    try:
        day = datetime.fromisoformat(value.partition(" to ")[0]).date().isoformat()
    except ValueError:
        return None
    return None if day == "1970-01-01" else day


def metadata(rows, fingerprint, snapshot: Path | None = None) -> dict[int, list[list]]:
    """Assign 1-based record and event aliases once, in first-citation order."""
    keys = dict.fromkeys(key for row in rows for key in row["ids"])
    index = {}
    if snapshot is not None:
        cards, _ = cr.snapshot(snapshot)
        if cp.digest(cards) != fingerprint:
            raise ValueError("Snapshot does not match the frozen profile")
        index = {card["id"]: card for card in cards if card["id"] in keys}
        if index.keys() != keys.keys():
            raise ValueError("Unavailable evidence in frozen profile")

    records, events = {}, {}
    for alias, key in enumerate(keys, 1):
        card = index.get(key, {})
        event = card.get("event")
        episode = events.setdefault(event, len(events) + 1) if event else None
        source, action = card.get("source", "unknown"), card.get("action", "unknown")
        if not isinstance(source, str) or not isinstance(action, str):
            raise ValueError("Invalid evidence metadata")
        records[key] = [alias, episode, source, action, _day(card.get("date"))]
    return {row["rank"]: [records[key] for key in row["ids"]] for row in rows}


def summary(ranks, meta) -> dict:
    """Count each cited record once, including when several claims use it."""
    records = {r[0]: r for rank in ranks for r in meta[rank]}
    events = {r[1] for r in records.values() if r[1] is not None}
    days = {r[4] for r in records.values() if r[4] is not None}
    return dict(records=len(records), events=len(events), days=len(days),
                first=min(days, default=None), last=max(days, default=None),
                actions=dict(Counter(r[3] for r in records.values())))
