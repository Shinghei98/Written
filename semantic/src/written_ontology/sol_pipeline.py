"""Shared Sol model identity, canonical serialization and evidence diagnostics."""
from __future__ import annotations
import hashlib
import json
import os
from .sol_evidence import CALENDARS, PERSONAL, SOURCES

# Select once before the readers, request keys and signed evidence import MODEL.
NOVA_MODEL = "us.amazon.nova-pro-v1:0"
MODEL = "gpt-6.2-sol"
if os.environ.get("AWS_EXECUTION_ENV") == "AWS_ECS_FARGATE" and os.environ.get("AWS_REGION") == "us-east-1":
    MODEL = {"campus-us-sol61": "gpt-6.1-sol", "campus-us-nova-pro": NOVA_MODEL}.get(
        os.environ.get("WRITTEN_PROFILE_MODE"), MODEL)


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(data):
    return hashlib.sha256(data.encode()).hexdigest()


def rank(claim, index, at, *, extra_layout=None):
    """Report evidence strength separately from the investigator's ordering."""
    from .mapping import SOURCE_LAYOUT
    from .models import Evidence
    from .scoring import FusionEngine
    layout = {s: SOURCE_LAYOUT.get(s, (s, s)) for s in SOURCES | PERSONAL}
    for s, fallback in (extra_layout or {}).items():
        layout.setdefault(s, SOURCE_LAYOUT.get(s, fallback))
    for s in CALENDARS | {"personal_calendar"}:
        layout[s] = ("calendar", "calendar")
    layout["personal_photos"] = ("photos", "photos")
    engine = FusionEngine(additional_source_layout=layout)
    cards = [index[i] for i in claim["ids"]]
    events = {c["event"] for c in cards if c["event"]}
    key = "draft:" + _sha(claim["label"].casefold())[:16]
    votes = {}
    for c in cards:
        source = c["source"]
        channel, group = layout[source]
        lineage = c["event"] or _sha(_json([source, c["context"].casefold()]))
        weight = {"Explicit like": .92, "Ordered": .85, "Active course": .9, "Recently played": .6,
                  "Library track": .5, "On-device aggregate image label": .25,
                  "Screenshot": .35, "Saved image": .6, "Camera capture": .65,
                  "Scheduled flight journey": .9, "Booking recorded": .9,
                  "Scheduled flight leg": .9, "Scheduled entry": .45, "Future plan": .25,
                  "Searched": .75, "Subscribed": .7, "Watched": .45, "Liked video": .8}.get(c["action"], .55)
        recency = 1.0
        if c["date"] and len(c["date"]) in {7, 10}:
            months = (int(at[:4])-int(c["date"][:4]))*12 + int(at[5:7])-int(c["date"][5:7])
            recency = .6 + .4 * 2 ** (-max(0, months) / 36)
        vote = Evidence(c["id"], key, source, channel, group, lineage, 1.0, weight, 1.0,
                        recency_weight=recency)
        if lineage not in votes or votes[lineage].raw_contribution < vote.raw_contribution:
            votes[lineage] = vote
    score = engine.score(key, list(votes.values()))
    # Saturating support within a source, with separate reward for breadth.
    scale = 1.0 if claim["confidence"] == "supported" else .72
    return dict(claim, score=round(scale*100*score.strength), event_count=len(events),
                evidence_basis="inference" if claim["kind"] != "experience" else "record-backed experience",
                sources=sorted({c["source"] for c in cards}))
