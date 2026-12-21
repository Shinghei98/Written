"""Synthetic interest and experience cases through final delivery."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import card_delivery as delivery
import run_sol_analysis as sol
import swipe_receipts as sr
from test_composition_contract import bound, finding, packet
from test_run_sol_analysis import OWNER
from written_ontology.question_concepts import question_id


class InterestScope(TestCase):
    def setUp(self):
        self.enterContext(patch.object(sol, "_codex", side_effect=AssertionError("offline only")))
        self.observations = [
            dict(id="t1", source="youtube", action="Playlist addition", date=None,
                 event="e1", context="金継ぎ入門 · Studio"),
            dict(id="t2", source="amazon", action="Ordered", date=None,
                 event="e2", context="Gold lacquer repair kit"),
        ]

    def check_cards(self, *findings):
        data, _ = packet(self.observations, *findings)
        with TemporaryDirectory() as folder:
            project = SimpleNamespace(owner=OWNER, root=Path(folder))
            cards, _ = delivery.sealed(sr._json(data).encode(), sr.digest(data),
                                       project.root, lambda: None, (), owner=OWNER)
        return cards

    def test_sparse_interest_keeps_one_exact_citation(self):
        card, = self.check_cards(finding("topic", "kintsugi", 1))
        self.assertEqual(card["question"], "Are you interested in kintsugi?")
        self.assertEqual(card["evidence_ids"], ["t1"])
        self.assertEqual(card["id"], question_id(card["question"]))

    def test_experience_and_named_work_can_survive_single_records(self):
        activity, = self.check_cards(finding("activity", "repairing ceramics", 1))
        self.assertEqual(activity["intent"], "activity_experience")
        self.observations[0].update(source="steam", action="Played", context="Beacon Orchard")
        game, = self.check_cards(finding("game", "Beacon Orchard", 1))
        self.assertEqual(game["intent"], "game_experience")
        self.assertEqual(game["evidence_ids"], ["t1"])

    def test_concept_needs_positive_support_and_cannot_borrow_other_evidence(self):
        self.observations[0].update(action="Liked video", context="Could an oven run on moonlight? · Lab")
        row = finding("topic", "renewable energy", 1, role="context")
        self.assertEqual(self.check_cards(row), [])
        row["evidence"][0]["role"] = "indirect"
        card, = self.check_cards(row)
        self.assertEqual(card["evidence_ids"], ["t1"])
        self.assertEqual(card["confidence"], "tentative")

    def test_original_language_must_match_the_named_target(self):
        self.observations[0].update(action="Liked video", context="金継ぎ入門 · Studio")
        named = finding("creator", "Kintsugi Academy", 1, original="金継ぎ入門")
        card, = self.check_cards(named)
        self.assertIn("Kintsugi Academy (金継ぎ入門)", card["question"])
        self.assertFalse(self.check_cards(dict(named, original="陶芸教室")))
        self.observations[0]["action"] = "Unverified AI interpretation"
        self.assertFalse(self.check_cards(named))

    def test_corroboration_counts_only_distinct_known_events(self):
        rows = [finding("topic", "kintsugi", i) for i in (1, 2)]
        for event, count in (("e2", 2), (None, 1), ("e1", 1)):
            with self.subTest(event=event):
                self.observations[1]["event"] = event
                card, = self.check_cards(*rows)
                self.assertEqual(card["evidence_ids"], ["t1", "t2"])
                self.assertEqual(card["counts"]["events"], count)

    def test_reader_cannot_upgrade_confidence_or_invent_citations(self):
        valid = finding("topic", "Kintsugi", 1)
        for invalid in (dict(valid, confidence="supported"), finding("topic", "Kintsugi", 3)):
            _, result = bound(self.observations, invalid, valid)
            self.assertEqual(sum(result["rejected"].values()), 1)
            claim, = result["claims"]
            self.assertEqual(claim["ids"], ["t1"])
            self.assertEqual(claim["confidence"], "tentative")

