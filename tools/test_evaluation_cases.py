"""Offline checks of preview and final delivery from synthetic, frozen reader decisions."""
from copy import deepcopy
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import card_delivery as delivery
import run_sol_analysis as sol
import swipe_receipts as receipts
from test_composition_contract import finding, packet as bind_packet
from evaluate_review import evaluate_review
from written_ontology.v1.evaluation import Fact, Review
from test_run_sol_analysis import OWNER
from written_ontology.v1 import Packet, Proposition, Store


def observation(key, source, action, context, event):
    return dict(id=key, source=source, action=action, context=context, event=event, date="2025-05-22")


class EvaluationCases(TestCase):
    def deliver(self, observations, *findings):
        """Pass one frozen direct reply through final delivery."""
        data, _ = bind_packet(observations, *findings)
        with TemporaryDirectory() as folder:
            project = SimpleNamespace(owner=OWNER, root=Path(folder))
            final, view = delivery.sealed(receipts._json(data).encode(), receipts.digest(data),
                                          project.root, lambda: None, (), owner=OWNER)
        self.raw, self.view = receipts._json(data).encode(), view
        result = self.grade({q["ontology_trace"]["proposition"]: "true" for q in final})
        self.assertEqual([item["card"] for item in result["questions"]], [q["id"] for q in final])
        return final, view

    def grade(self, answers, *, view=None, synthetic=True, **opts):
        with patch("written_ontology.v1.cards.Deck.schedule", side_effect=AssertionError("Re-selected")):
            return evaluate_review(self.raw, view or self.view, owner=OWNER, version="fixture",
                                   synthetic=synthetic, responses=answers,
                                   reference=opts.pop("reference", {}), **opts)

    def setUp(self):
        self.enterContext(patch.object(sol, "_codex", side_effect=AssertionError("offline only")))

    def test_creator_over_video_format(self):
        cards, view = self.deliver(
            [observation("a", "youtube", "Liked video", "Mira Vale — painting demonstration", "view")],
            finding("creator", "Mira Vale", 1),
            finding("topic", "concert close-up clips", 1))
        self.assertEqual(view["outcomes"], {"c1": "ask", "c2": "internal"})
        self.assertEqual([c["subject"] for c in cards], ["Mira Vale"])

    def test_instrument_over_exercises(self):
        cards, view = self.deliver(
            [observation("a", "amazon", "Ordered", "Bassoon exercises for beginners", "order")],
            finding("instrument", "bassoon", 1),
            finding("topic", "bassoon exercises", 1))
        self.assertEqual(view["outcomes"], {"c1": "ask", "c2": "internal"})
        self.assertEqual([c["subject"] for c in cards], ["playing bassoon"])

    def test_routine_purchase(self):
        cards, view = self.deliver(
            [observation("a", "amazon", "Ordered", "Replacement drain seal for a leak", "order")],
            finding("topic", "plumbing", 1, role="context"))
        self.assertNotIn("ask", view["outcomes"].values())
        self.assertFalse(cards)

    def test_three_photos_one_outing(self):
        cards, _ = self.deliver(
            [observation(i, "photos", "Camera capture", "Genoa harbour " + i, "trip") for i in "abc"],
            finding("city", "Genoa", 1, 2, 3))
        card, = cards
        self.assertCountEqual(card["evidence_ids"], ["a", "b", "c"])
        self.assertEqual(card["ontology_trace"]["direct_episodes"], 1)

    def test_independent_orders_increase_support(self):
        def support(event):
            cards, _ = self.deliver(
                [observation("a", "amazon", "Ordered", "Bookbinding awl", "order-1"),
                 observation("b", "amazon", "Ordered", "Binding thread", event)],
                finding("activity", "bookbinding", 1, 2))
            card, = cards
            return card["ontology_trace"]
        same, different = support("order-1"), support("order-2")
        self.assertEqual((same["direct_episodes"], different["direct_episodes"]), (1, 2))
        self.assertGreater(float(different["support"]), float(same["support"]))

    def test_one_author_across_languages(self):
        cards, _ = self.deliver(
            [observation("a", "youtube", "Liked video", "Han Mira", "view"),
             observation("b", "x", "Bookmark", "한미라", "save")],
            finding("creator", "Han Mira", 1),
            finding("creator", "Han Mira", 2, original="한미라"))
        card, = cards
        self.assertCountEqual(card["evidence_ids"], ["a", "b"])

    def test_participation_and_interest(self):
        observations = [observation("a", "sports", "Logged activity", "Fencing lesson", "lesson"),
                        observation("b", "youtube", "Liked video", "Fencing final", "view")]
        row = finding("activity", "fencing", 1, role="diagnostic")
        row["evidence"].extend([dict(ids=[2], role="context"), dict(ids=[2], role="enjoyment_targeted")])
        _, view = self.deliver(observations, row)
        self.assertEqual({r["relationship"]: (r["diagnosticity"]["verdict"],
                                               [c["id"] for c in r["contributions"]])
                          for r in view["ontology"]["rows"]},
                         {"experience": ("ask", ["a"]), "interest": ("ask", ["b"])})
        experience, interest = [q["ontology_trace"]["proposition"] for q in view["questions"]]
        for response in ("false", "skip", "neutral", None):
            script = {interest: "true"}
            if response:
                script[experience] = response
            result = self.grade(script)
            self.assertEqual(result["checkpoints"][0]["asserted"], {})
            self.assertEqual(result["checkpoints"][1]["shown"], 1)
            self.assertNotIn(interest, result["checkpoints"][1]["asserted"])
        result = self.grade({experience: "true", interest: "false"})
        self.assertEqual(result["checkpoints"][1]["asserted"], {experience: "explicit"})
        # Both owner answers may be available from direct corrections, regardless of swipe order.
        packet = Packet(OWNER, sol.MODEL, [dict(r, owner=OWNER, synthetic=True) for r in observations],
                        allowed_sources={"sports", "youtube"}, synthetic=True)
        for tried, likes in product(("true", "false"), repeat=2):
            with self.subTest(tried=tried, likes=likes), Store(synthetic=True) as store:
                store.register("f", "activity", "Fencing", seed=True)
                for i, (claim, answer) in enumerate(((Proposition("f", "experience", "tried"), tried),
                                                     (Proposition("f", "interest"), likes))):
                    ref = store.record(packet, claim, [observations[i]["id"]], reason="Synthetic.")
                    store.respond(OWNER, ref, answer, event_id=str(i))
                self.assertEqual({e["relationship"]: e["truth"] for e in store.examples(OWNER)},
                                 {"experience": tried == "true", "interest": likes == "true"})

    def test_frozen_review_does_not_reselect_or_promote_an_ask(self):
        self.deliver([observation("a", "youtube", "Liked video", "Avalon", "video")],
                     finding("creator", "Avalon", 1))
        key = self.view["questions"][0]["ontology_trace"]["proposition"]
        run = self.grade({key: "true"}, reference={key: Fact(True, ("a",))},
                         reviews={key: Review(("a",), ("ask",), True, True)})
        self.assertEqual(run["checkpoints"][0]["asserted"], {})
        self.assertEqual(run["checkpoints"][1]["meaningful_recovered"], 1)
        with self.assertRaises(ValueError):
            self.grade({}, synthetic=False)
        grant = {(OWNER, receipts.digest(self.view))}
        with self.assertRaisesRegex(ValueError, "Dataset"):
            self.grade({}, synthetic=False, eligible_reviews=grant)
        bad = deepcopy(self.view)
        bad["questions"][0]["evidence_ids"] = ["other"]
        with self.assertRaises(ValueError):
            self.grade({}, view=bad, synthetic=False, eligible_reviews=grant)
        with self.assertRaises(ValueError):
            self.grade({}, view=bad)
        with self.assertRaises(ValueError):
            self.grade({}, excluded=("a",))
        self.raw += b" "
        with self.assertRaises(ValueError):
            self.grade({})

    def test_documented_visit_stays_unknown_until_owner_response(self):
        self.deliver([observation("a", "photos", "Camera capture", "Via Bay", "trip")],
                     finding("city", "Via Bay", 1, role="diagnostic"))
        self.assertEqual(self.view["outcomes"], {"c1": "ask"})
        row, = self.view["ontology"]["rows"]
        key = row["proposition"]
        run = self.grade({}, reference={key: Fact(True, ("a",))})
        self.assertTrue(all(p["asserted"] == {} for p in run["checkpoints"]))
        self.assertEqual([q["key"] for q in run["questions"]], [key])
        for answer in ("true", "false", "skip", "neutral"):
            points = self.grade({key: answer})["checkpoints"]
            self.assertEqual(points[0]["asserted"], {})
            self.assertEqual(points[1]["asserted"], {key:"explicit"} if answer == "true" else {})

    def test_older_unmapped_decision_cannot_be_scored_as_a_win(self):
        from written_ontology.v1.evaluation import compare
        self.deliver([observation("a", "photos", "Camera capture", "Hill City", "trip")],
                     finding("city", "Hill City", 1, role="diagnostic"))
        current = self.grade({})
        # A legacy omitted question with no saved disposition cannot be reconstructed.
        self.view["questions"] = []
        row, = self.view["ontology"]["rows"]
        row.update(selected=False, decision="review_only")
        del row["outcome"]
        legacy = self.grade({})
        self.assertEqual(legacy["config"]["unmapped"], 1)
        self.assertEqual(legacy["checkpoints"][0]["asserted"], {})
        self.assertEqual(compare(legacy, current)["paired"][1]["verdict"], "inconclusive")

    def test_a_city_answer_keeps_the_attraction_tentative(self):
        _, view = self.deliver(
            [observation("a", "photos", "Camera capture", "Tower Bay", "visit"),
             observation("b", "photos", "Camera capture", "Art museum", "visit")],
            finding("city", "Tower Bay", 1), finding("city", "Art museum", 2, role="context"))
        key = view["questions"][0]["ontology_trace"]["proposition"]
        run = self.grade({key: "true"})
        point = run["checkpoints"][1]
        self.assertEqual(point["asserted"], {key: "explicit"})
        self.assertIn("review_only", point["decisions"].values())
        self.assertEqual(run["audit"][key]["ids"], ["a"])
