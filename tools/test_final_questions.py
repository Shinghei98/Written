"""One generation throughout the reader, selector, live publisher and signed reports."""
from copy import deepcopy
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import card_delivery
import live_card_policy as policy
from personality_worker import NotReady
import refresh_live_previews
import refresh_personality_deck
import run_sol_analysis as sol
import swipe_receipts as receipts
from test_composition_contract import finding, packet, bound
from test_live_card_policy import report
from test_run_sol_analysis import OWNER, IMPORT


class FinalQuestions(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.project = SimpleNamespace(owner=OWNER, root=self.root)
        self.enterContext(patch.object(sol, "_codex",side_effect=AssertionError("Unexpected second reader")))
        self.rows = report("Boat school", "Class booking")["evidence"]
        self.rows[1].update(source="amazon",action="Ordered")
        self.finding = finding("activity","rowing",1,2,enjoyment="targeted")
        self.data, self.inputs = packet(self.rows, self.finding)

    def sealed(self, data):
        raw = receipts._json(data).encode()
        return card_delivery.sealed(raw,receipts.sha256(raw).hexdigest(),self.root,lambda:None,())[0]

    def test_delivery_requires_global_receipt_and_sealed_stage(self):
        data = deepcopy(self.data)
        del data["investigation"]
        with self.assertRaisesRegex(ValueError, "global investigation"):
            self.sealed(data)
        cards = self.sealed(self.data)
        for card in cards:
            self.assertEqual({r["source"] for r in card["_trace"]["records"]}, {"x","amazon"})
        cards[0]["_trace"]["stage"] = "preview"
        with self.assertRaises(ValueError):
            card_delivery.validate(cards)

    def test_soundtrack_keeps_work_and_artist_playable_and_genre_editable(self):
        from test_music_catalogue import song
        import claim_review
        item = song(1, title="From Hidden Bay")
        data, inputs = packet([item], finding("group", "North Lights", 1, parent="Jazz"),
                              finding("genre", "Jazz", 1),
                              finding("interest_work", "Hidden Bay", 1))
        digest = receipts.digest(data)
        final, view = card_delivery.sealed(receipts._json(data).encode(), digest, self.root,
                                           lambda:None, (), owner=OWNER)
        cards = final
        self.assertCountEqual([q["subject"] for q in cards], ["Hidden Bay", "North Lights"])
        work, = [q for q in cards if q["form"] == "interest_work"]
        artist, = [q for q in cards if q["form"] == "group"]
        self.assertEqual(work["question"], "Are you interested in Hidden Bay?")
        self.assertNotIn("music_rank", work["_trace"])
        self.assertEqual(work["evidence_ids"], artist["evidence_ids"])
        self.assertEqual(len(artist["_trace"]["music_rank"]["genres"]), 1)
        row, = [r for r in view["ontology"]["rows"] if r["form"] == "genre"]
        self.assertEqual((row["outcome"], row["selected"]), ("internal", False))
        entries, _, _ = claim_review.inventory(data, digest, (), review=view)
        summary, = [e for e in entries if e["kind"] == "other"]
        self.assertEqual(summary["confidence"], "tentative")
        self.assertEqual([e["action"] for e in summary["evidence"]], ["Explicit like"])
        self.assertEqual(summary["id"], "K" + row["proposition"][:32])

    def test_stale_or_detached_provenance_cannot_refresh_or_trigger_a_reader(self):
        for wrong in ("reader-0",None):
            with self.assertRaises(ValueError):
                self.sealed(dict(self.data,review_mode=wrong))
            bad = deepcopy(self.data)
            bad["eligibility"]["c1"]["origin"] = wrong
            with self.assertRaises(ValueError):
                self.sealed(bad)
        self.assertFalse(hasattr(refresh_live_previews,"publish"))
        self.assertFalse(hasattr(refresh_personality_deck,"Refresh"))
        for entry in ("JOINT","LEGACY_REVIEW","_panel","_legacy_request_key","_editor"):
            self.assertFalse(hasattr(sol,entry))
        with self.assertRaises(ValueError):
            policy.select(report("no binding"))

    def test_prior_generation_and_relabelled_operator_results_are_ineligible(self):
        for field,value in (("stage","refresh"),("_refresh",True),("implementation","old")):
            cards = self.sealed(self.data)
            cards[0]["_trace"][field] = value
            with self.assertRaises(ValueError):
                card_delivery.validate(cards)
        cards = self.sealed(self.data)
        cards[0]["_trace"]["ontology"]["selection_version"]="written-cards-9"
        with self.assertRaises(ValueError):
            card_delivery.validate(cards)

    def test_no_cross_owner_or_incorrect_order_rebinding(self):
        for field in ("ids","label"):
            changed = deepcopy(self.data)
            if field=="ids":
                changed["claims"][0][field].reverse()
            else:
                changed["claims"][0][field]="changed"
            with self.assertRaises(ValueError):
                self.sealed(changed)
        self.data["evidence"][0]["owner"]="different"
        with self.assertRaises(ValueError):
            policy.select(self.data,owner=OWNER)

    def test_second_watcher_cannot_start_a_reader_for_same_owner(self):
        import personality_worker as worker
        with worker._owner_lock(self.project):
            with self.assertRaises(BlockingIOError):
                worker.drain(self.project)

    def test_prior_exclusions_must_be_for_the_same_report(self):
        path = self.root/"reviewed-deck.json"
        path.write_text(receipts._json(dict(prediction_sha256="current",excluded_evidence_ids=["e2"])))
        self.assertEqual(refresh_personality_deck.prior_exclusions(self.root,"current"),{"e2"})
        with self.assertRaisesRegex(NotReady, "Previous review"):
            refresh_personality_deck.prior_exclusions(self.root,"other")
