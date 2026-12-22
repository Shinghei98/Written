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

    def test_global_order_through_validation_pooling_and_delivery(self):
        from test_composition_contract import reviewed_packet
        from written_ontology.sol_standalone import ranking
        evidence = report("Orchard workshop", "River Poems", "Lichen guide",
                          "Lichen exhibit", "River Poems audiobook", "Forest ecology")["evidence"]
        job, result = bound(evidence,
            finding("activity", "grafting trees", 1, role="indirect"),
            finding("city", "Absent", 99),
            finding("book", "River Poems", 2),
            finding("topic", "ecology", 3, 4, 6, role="diagnostic"),
            finding("book", "River Poems", 5),
            finding("specialty", "lichen ecology", 3, parent="ecology"))
        self.assertEqual([i["slot"] for i in result["items"]], [1, 3, 4, 5, 6])
        index = {e["id"]:e for e in evidence}
        pool = sol.recall._investigated(dict(result["investigation"], claims=result["claims"]), index)
        data, items = reviewed_packet(job, result, keys=list(pool))
        data["claims"] = ranking(index, pool, data["snapshot"])
        for row, item in zip(data["claims"], items, strict=True):
            row["ontology"] = item["annotation"]
        cards = self.sealed(data)
        self.assertEqual([q["subject"] for q in cards],
                         ["grafting trees", "River Poems", "ecology", "lichen ecology"])
        self.assertEqual(cards[1]["claim_ids"], ["C002", "C004"])
        self.assertEqual(cards[1]["evidence_ids"], ["e2", "e5"])
        self.assertEqual(cards[3]["requires_yes"], cards[2]["id"])
        self.assertEqual(cards[0]["confidence"], "tentative")
        self.assertTrue(all("music_rank" not in q["_trace"] for q in cards))
        card_delivery.validate(cards)

    def test_specific_experience_can_stand_alone_without_claiming_completion_or_taste(self):
        for form, activity in (("cooking", "Making dumplings"), ("baking", "Baking sourdough"),
                               ("activity", "Cooking paella"), ("activity", "Building a canoe")):
            with self.subTest(form=form):
                evidence = report("Project kit and supplies")["evidence"]
                evidence[0].update(source="amazon",action="Ordered")
                data, _ = packet(evidence, finding(form, activity, 1))
                card, = self.sealed(data)
                self.assertEqual((card["subject"],card["intent"]), (activity,"activity_experience"))
                self.assertEqual(card["strength"], "moderate")
                self.assertEqual(card["confidence"], "tentative")
                context, _ = packet(evidence, finding(form, activity, 1, role="context"))
                self.assertFalse(self.sealed(context))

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

    def test_artist_credits_remain_evidence_for_work_and_internal_genre(self):
        from test_music_catalogue import song
        from test_composition_contract import reviewed_packet
        import claim_review
        item = song(1, title="From Hidden Bay")
        item["music"] = dict(title="From Hidden Bay", artist="North Lights", composer="A. Stone")
        job, result = bound([item], finding("group","North Lights",1),
                            finding("solo","A. Stone",1),
                            finding("genre","Jazz",1), finding("interest_work","Hidden Bay",1))
        self.assertEqual([f["slot"] for f in result["items"]], [3,4])
        self.assertEqual(job.payload["evidence"][0][4], item["music"])
        data, _ = reviewed_packet(job, result)
        digest = receipts.digest(data)
        cards, view = card_delivery.sealed(receipts._json(data).encode(), digest, self.root,
                                           lambda:None, (), owner=OWNER)
        work, = cards
        self.assertEqual(work["question"], "Are you interested in Hidden Bay?")
        self.assertEqual(work["evidence_ids"], [item["id"]])
        self.assertNotIn("music_rank", work["_trace"])
        bad = deepcopy(cards)
        bad[0]["_trace"]["music_rank"] = {"score": 1}
        with self.assertRaises(ValueError):
            card_delivery.validate(bad)
        row, = [r for r in view["ontology"]["rows"] if r["form"] == "genre"]
        self.assertEqual((row["outcome"], row["selected"]), ("internal", False))
        entries, _, _ = claim_review.inventory(data, digest, (), review=view)
        summary, = [e for e in entries if e["id"] == "K" + row["proposition"][:32]]
        self.assertEqual(summary["kind"], "interest")
        self.assertEqual(summary["confidence"], "tentative")
        self.assertEqual([e["action"] for e in summary["evidence"]], ["Explicit like"])
        self.assertNotIn("answer", summary)

    def test_stale_or_detached_provenance_cannot_refresh_or_trigger_a_reader(self):
        for wrong in ("reader-0","global-investigation-v2",None):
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
