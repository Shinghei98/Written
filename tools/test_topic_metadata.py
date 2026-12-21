"""Synthetic, offline checks of the frozen evidence boundary for topic review."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import concise_profile as cp
import concept_replay as cr
from topic_metadata import metadata, summary


class TopicMetadata(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = [dict(rank=1, ids=["photo-B", "photo-A"]),
                     dict(rank=2, ids=["photo-A", "saved", "watched"])]
        self.cards = [
            dict(id="unused", source="other", action="Withheld", event="private", date=None),
            dict(id="photo-A", source="photos", action="Camera capture", event="outing",
                 date="2025-06-15", context="private", scan={"ocr": "private"}),
            dict(id="photo-B", source="photos", action="Camera capture", event="outing",
                 date="2025-06-15"),
            dict(id="saved", source="library", action="Saved", event=None, date="1970-01-01"),
            dict(id="watched", source="video", action="Watched", event="view",
                 date="2025-05-01 to 2025-05-04"),
        ]

    def snapshot(self, excluded=()):
        run, sealed = self.root/"run", self.root/"sealed"
        cr.write(run/"evidence.json", self.cards)
        proof = dict(cards=cr.recall.sha(run/"evidence.json"), inputs={}, snapshot="2025-12")
        cr.write(run/"proof.json", proof)
        cr.write(sealed/"predictions.json", dict(evidence=self.cards))
        digest = cr.recall.sha(sealed/"predictions.json")
        cr.write(sealed/"freeze.json", dict(inputs=proof, prediction_sha256=digest))
        cr.write(self.root/"reviewed-deck.json", dict(prediction_sha256=digest,
                                                    excluded_evidence_ids=list(excluded)))
        return cp.digest([c for c in self.cards if c["id"] not in excluded])

    def test_only_cited_metadata_and_distinct_events_across_claims(self):
        meta = metadata(self.rows, self.snapshot(), self.root)
        self.assertEqual(meta, {
            1: [[1, 1, "photos", "Camera capture", "2025-06-15"],
                [2, 1, "photos", "Camera capture", "2025-06-15"]],
            2: [[2, 1, "photos", "Camera capture", "2025-06-15"],
                [3, None, "library", "Saved", None],
                [4, 2, "video", "Watched", "2025-05-01"]],
        })
        self.assertEqual(summary([1], meta)["events"], 1)
        self.assertEqual(summary([2, 1, 2], meta), dict(
            records=4, events=2, days=2, first="2025-05-01", last="2025-06-15",
            actions={"Camera capture": 2, "Saved": 1, "Watched": 1}))

    def test_no_snapshot_only_reveals_overlap(self):
        with patch.object(cr, "snapshot", side_effect=AssertionError):
            meta = metadata(self.rows, "unused")
        self.assertEqual(meta, {rank: [[n, None, "unknown", "unknown", None] for n in aliases]
                                for rank, aliases in [(1, [1, 2]), (2, [2, 3, 4])]})
        self.assertEqual(summary([1, 2], meta), dict(
            records=4, events=0, days=0, first=None, last=None, actions={"unknown": 4}))
        self.assertEqual(summary([], meta), dict(
            records=0, events=0, days=0, first=None, last=None, actions={}))

    def test_missing_and_incomplete_dates_never_invent_days(self):
        for card, value in zip(self.cards[1:], [None, "2025-04", "2025-02-29", "1970-01-01T00:00:00Z"]):
            card["date"] = value
        meta = metadata(self.rows, self.snapshot(), self.root)
        self.assertEqual(summary([1, 2], meta)["days"], 0)

    def test_wrong_snapshot_and_excluded_citations_fail_closed(self):
        original = self.snapshot()
        updated = self.snapshot(["saved"])
        with self.assertRaisesRegex(ValueError, "Snapshot"):
            metadata(self.rows, original, self.root)
        with self.assertRaisesRegex(ValueError, "Unavailable evidence"):
            metadata(self.rows, updated, self.root)
