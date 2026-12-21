"""Generate an interactive interview from the synthetic v0.1 fixture only."""

from pathlib import Path
from tempfile import TemporaryDirectory

from ..model_v0.feedback import replay
from ..model_v0.intake import digest, freeze
from ..model_v0.store import prepare, publish
from .questions import build_topics
from .study import template


def example(destination):
    if destination.exists():
        raise FileExistsError("Choose a new file for the synthetic interview")
    source = Path(__file__).resolve().parents[3] / "fixtures/model_v0/reader-feed.json"
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        freeze(source, root / "frozen")
        review = prepare(root / "frozen", root / "case", "SYNTHETIC")
    claim = next(c for c in review["claims"] if c["id"] == "C0003")
    display = {
        "at": "2026-05-31T18:00:00Z",
        "claim_id": claim["id"],
        "surface": "list",
        "exposure_id": "e1",
    }
    events = [
        {
            **display,
            "action": "shown",
            "event_id": "e1",
            "position": claim["rank"],
            "kind": claim["kind"],
            "label": claim["label"],
        },
        {**display, "action": "no", "event_id": "e2"},
    ]
    prompts = build_topics(review, replay(review, events), {"topics": "Paper marbling"})
    packet = {
        "schema": "written-interview-v2",
        "wave": "baseline",
        "participant_id": review["participant_id"],
        "run_id": review["run_id"],
        "topics": prompts["topics"],
        "queue": prompts["queue"],
    }
    packet["packet_id"] = digest(packet)
    publish(destination, template("interview", packet))
