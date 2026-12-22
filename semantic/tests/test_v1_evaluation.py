"""Paired quality and card cost. Invented examples only."""

from datetime import date
from unittest.mock import patch
import json
import unittest

from written_ontology.v1 import Packet, Proposition, Store
from written_ontology.v1.__main__ import eval_demo
from written_ontology.v1.evaluation import Fact, Review, compare, evaluate, grade


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.owner = "fixture"
        rows = [
            dict(id=str(i), source="calendar", action="Booking recorded", date="2030-01",
                 owner=self.owner, synthetic=True, event="outing" if i < 2 else str(i),
                 context="Example record " + str(i)) for i in range(16)
        ]
        rows[-1]["event"] = None
        self.packet = Packet(self.owner, "fixture-model", rows, allowed_sources={"calendar"},
                             synthetic=True)
        self.props = [Proposition("item-" + str(i), "interest") for i in range(len(rows))]

    def draft(self, claims, *, reference=None, responses=None, **opts):
        with Store(synthetic=True) as store:
            for i, config in claims.items():
                prop = self.props[i]
                kind = "activity" if prop.relationship == "experience" else "concept"
                store.register(prop.term, kind, prop.term, seed=True)
                fields = dict(confidence="supported", question=f"Is {prop.term} an interest?",
                              value="Test a possible interest.", ids=[str(i)])
                fields.update(config)
                store.record(self.packet, prop, reason="Synthetic signal", **fields)
            return evaluate(store, [self.packet], version="local", as_of=date(2030, 5, 1),
                            reference=reference or {}, responses=responses or {}, **opts)

    def test_omitted_one_off_and_same_name_different_action(self):
        a, b, c, d = self.props[:4]
        tried = Proposition(a.term, "experience", "tried")
        result = self.draft({0: {}}, inferred=[a], responses={a: "true"}, discovered=[a, b],
                            reference={a: Fact(True, ("0",)), b: Fact(True, ("0", "1")),
                                       c: Fact(True), d: Fact(True, ("15",)),
                                       tried: Fact(True, ("0",))})
        point = result["checkpoints"][0]
        self.assertEqual((point["recovered"], point["eligible"], point["missed"]), (1, 4, 3))
        self.assertEqual((point["one_event"], point["one_event_missed"]), (3, 2))
        self.assertEqual(point["outside_coverage"], 1)
        self.assertEqual(point["by_kind"]["experience"]["missed"], 1)
        self.assertEqual(point["decisions"][b.key(self.owner)], "not_in_draft")
        self.assertEqual(point["decisions"][tried.key(self.owner)], "undiscovered")
        self.assertFalse(result["audit"][d.key(self.owner)]["one_event"])

    def test_activity_interest_needs_its_own_support_and_never_proves_participation(self):
        with Store(synthetic=True) as store:
            store.register("glass", "activity", "Glassblowing")
            like = Proposition("glass", "interest")
            tried = Proposition("glass", "experience", "tried")
            store.record(self.packet, like, ["0"], reason="A demonstration booking.",
                         confidence="supported", question="Do you like glassblowing?",
                         value="Check interest separately from participation.")
            report = evaluate(store, [self.packet], version="local", as_of=date(2030, 5, 1),
                              reference={like: Fact(True, ("0",)), tried: Fact(False)},
                              inferred=[like], responses={like: "true"})
        zero, five, ten = report["checkpoints"]
        self.assertEqual(zero["asserted"], {like.key(self.owner): "inferred"})
        for point in (five, ten):
            self.assertEqual(point["asserted"], {like.key(self.owner): "explicit"})
            self.assertEqual((point["shown"], point["recovered"], point["wrong"]), (1, 1, 0))

    def test_unknown_is_not_negative_and_swipes_are_not_the_answer_key(self):
        a, b, c, d = self.props[:4]
        report = self.draft({0: {}, 1: {}, 2: {}, 3: dict(confidence="tentative")},
                            inferred=[a, b, c], reference={a: Fact(False), b: Fact(True, ("1",)), d: Fact(False)},
                            responses={a: "false", b: "skip", c: "neutral", d: "true"})
        zero, five, ten = report["checkpoints"]
        self.assertEqual((zero["correct"], zero["wrong"], zero["unjudged"]), (1, 1, 1))
        self.assertEqual((five["shown"], five["skips"], five["neutral"]), (4, 1, 1))
        self.assertEqual((five["corrected"], five["wrong"], five["unjudged"]), (1, 1, 1))
        self.assertEqual(five["by_origin"]["explicit"]["wrong"], 1)
        self.assertEqual(ten["shown"], 4)
        self.assertEqual(five["asserted"], ten["asserted"])
        self.assertEqual(len(report["questions"]), 4)

    def test_unchanged_version_never_beats_itself_even_after_a_plateau(self):
        pool = dict.fromkeys(range(12), {})
        run = self.draft(pool, inferred=self.props[:12], reference={p: Fact(True, (str(i),)) for i,p in enumerate(self.props[:12])},
                         responses={p: "true" for p in self.props[:12]})
        self.assertEqual([r["shown"] for r in run["checkpoints"]], [0, 5, 10])
        self.assertEqual(len(run["questions"]), 10)
        result = compare(run, json.loads(json.dumps(run)))
        self.assertEqual(result["sustained_quality_cost"], dict(baseline=0, candidate=0))
        self.assertFalse(result["fewer_at_preserved_quality"])
        self.assertEqual({r["verdict"] for r in result["paired"]}, {"inconclusive"})
        self.assertEqual({r["exercised"] for r in result["paired"]}, {0})
        run["checkpoints"][0]["correct"] += 1
        with self.assertRaises(ValueError):
            compare(run, run)

    def test_different_reference_cannot_guide_the_same_cards(self):
        pool = {i: {} for i in range(7)}
        script = {p: "true" for p in self.props[:7]}
        a = self.draft(pool, reference={self.props[0]: Fact(False)}, responses=script)
        b = self.draft(pool, reference={self.props[0]: Fact(True, ("0",))}, responses=script)
        self.assertEqual(a["questions"], b["questions"])
        self.assertEqual(a["changes"], b["changes"])
        with self.assertRaises(ValueError):
            compare(a, b)

    def test_identical_hit_counts_cannot_hide_a_lost_one_off(self):
        a, b = self.props[:2]
        options = dict(reference={a: Fact(True, ("0",)), b: Fact(True, ("1",))},
                       responses={a: "true", b: "true"})
        before = self.draft({0: {}}, inferred=[a], **options)
        after = self.draft({1: {}}, inferred=[b], **options)
        with self.assertRaisesRegex(ValueError, "candidate"):
            compare(before, after)
        delta = compare(before, after, stage="discovery")["paired"][0]
        self.assertEqual(delta["lost_one_event"], [a.key(self.owner)])
        self.assertEqual(delta["gained"], [b.key(self.owner)])
        self.assertEqual(delta["verdict"], "tradeoff")

    def test_no_grounding_credit_for_lucky_guesses_or_unobserved_answers(self):
        prop = self.props[0]
        args = dict(inferred=[prop], reference={prop: Fact(True, ("1",))})
        old = self.draft({0: {"ids": ["0"]}}, **args)
        first = old["checkpoints"][0]
        self.assertEqual((first["correct"], first["recovered"], first["citation_gaps"]), (1, 0, 1))
        new = self.draft({0: {"ids": ["1"]}}, **args)
        with self.assertRaisesRegex(ValueError, "citations"):
            compare(old, new)
        comparison = compare(old, new, stage="discovery")
        # Citation coverage improved, but the changed evidence has no independent review.
        self.assertEqual(comparison["paired"][0]["gained"], [prop.key(self.owner)])
        self.assertEqual(comparison["paired"][0]["verdict"], "inconclusive")
        self.assertEqual(comparison["paired"][-1]["verdict"], "inconclusive")
        self.assertEqual(new["checkpoints"][-1]["missing_responses"], 1)
        self.assertEqual(new["checkpoints"][-1]["skips"], 0)
        self.assertIsNone(comparison["sustained_quality_cost"]["candidate"])

    def test_cost_saving_and_false_shortcut(self):
        good, tradeoff = eval_demo()["cases"]
        self.assertTrue(good["fewer_at_preserved_quality"])
        self.assertFalse(tradeoff["fewer_at_preserved_quality"])
        self.assertIsNone(tradeoff["sustained_quality_cost"]["candidate"])
        for case in (good, tradeoff):
            self.assertEqual(case["checkpoints"]["unsampled"][-1]["shown"], 9)
            self.assertEqual(case["checkpoints"]["representative"][-1]["shown"], 2)

    def test_trip_details_stay_tentative_after_confirming_the_city(self):
        city = Proposition("city", "experience", "visited")
        stop = Proposition("stop", "experience", "visited")
        with Store(synthetic=True) as store:
            store.register("city", "place", "Example City", subtypes=["City"])
            store.register("stop", "place", "Example Museum", subtypes=["Attraction"])
            receipt = store.record(self.packet, city, ["0"], reason="A booking.",
                                   question="Have you been to Example City?", value="Check the trip.")
            store.record(self.packet, stop, ["1"], reason="Event in the itinerary.", detail_of=receipt)
            result = evaluate(store, [self.packet], version="fixture", as_of=date(2030, 5, 1),
                              reference={city: Fact(True, ("0",)), stop: Fact(False)},
                              responses={city: "true"})
        last = result["checkpoints"][-1]
        self.assertEqual(last["shown"], 1)
        self.assertEqual(last["by_origin"]["explicit"]["correct"], 1)
        self.assertEqual(last["decisions"][stop.key(self.owner)], "linked_tentative")
        self.assertNotIn(stop.key(self.owner), last["asserted"])
        self.assertIsNone(result["audit"][stop.key(self.owner)]["shown_rank"])

    def test_supported_dish_remains_tentative_after_confirming_cuisine(self):
        cuisine = Proposition("cuisine", "interest")
        dish = Proposition("dish", "interest")
        with Store(synthetic=True) as store:
            store.register("cuisine", "concept", "Cuisine", subtypes=["Cuisine"])
            store.register("dish", "object", "Dish", subtypes=["Food"])
            receipt = store.record(self.packet, cuisine, ["0"], reason="Restaurant booking.",
                                   question="Do you like this cuisine?", value="Check cuisine preference.")
            store.record(self.packet, dish, ["1"], reason="Tasting menu.", detail_of=receipt,
                         confidence="supported")
            result = evaluate(store, [self.packet], version="fixture", as_of=date(2030, 5, 1),
                              reference={cuisine: Fact(True, ("0",)), dish: Fact(False)},
                              responses={cuisine: "true"})
        last = result["checkpoints"][-1]
        self.assertEqual(last["shown"], 1)
        self.assertEqual(last["by_origin"]["explicit"]["correct"], 1)
        self.assertEqual(last["decisions"][dish.key(self.owner)], "linked_tentative")
        self.assertEqual(last["asserted"], {cuisine.key(self.owner): "explicit"})
        self.assertIsNone(result["audit"][dish.key(self.owner)]["shown_rank"])

    def test_every_eligible_self_report_is_asked_by_default(self):
        with Store(synthetic=True) as store:
            for i, prop in enumerate(self.props[:3]):
                store.register(prop.term, "person", prop.term, domains=["Visual arts"])
                store.record(self.packet, prop, [str(i)], reason="A reported interest.",
                             confidence="supported", basis="reported", question=f"Do you like {prop.term}?",
                             value="Check this artist.")
            result = evaluate(store, [self.packet], version="fixture", as_of=date(2030, 5, 1),
                              reference={}, responses={self.props[0]: "true"})
        self.assertEqual(result["checkpoints"][0]["asserted"], {})
        self.assertCountEqual([q["key"] for q in result["questions"]],
                              [p.key(self.owner) for p in self.props[:3]])
        self.assertEqual(result["checkpoints"][-1]["asserted"], {self.props[0].key(self.owner): "explicit"})

    def test_frozen_historical_verification_still_exposes_an_inherited_error(self):
        group, member = [p.key(self.owner) for p in self.props[:2]]
        rows = {
            group: dict(kind="interest", ids=["0"], route="ask", decision="ready",
                        card="group", question="Do you like the group?", verified=[member]),
            member: dict(kind="interest", ids=["1"], route="internal", decision="detail"),
        }
        result = grade(self.owner, {e.id: e for e in self.packet.records}, rows, [group],
                       config={"version": "historical"}, synthetic=True, as_of=date(2030, 5, 1),
                       reference={group: Fact(True, ("0",)), member: Fact(False)}, responses={group: "true"})
        self.assertEqual(result["checkpoints"][-1]["by_origin"]["inherited"]["wrong"], 1)

    def test_tentative_claim_split_does_not_count_unasked_answers(self):
        a, b = self.props[:2]
        settings = dict(reference={a: Fact(True, ("0",)), b: Fact(False)},
                        reviews={a: Review(("0",), ("ask",), True, True),
                                 b: Review(("1",), ("ask", "infer"), True, True)},
                        responses={a: "true", b: "false"})
        first = self.draft({0: dict(confidence="tentative"), 1: {}}, inferred=[b], **settings)
        second = self.draft({0: dict(confidence="tentative")}, **settings)
        comparison = compare(first, second, stage="discovery")
        self.assertEqual(second["checkpoints"][0]["correct"], 0)
        self.assertEqual(second["checkpoints"][-1]["correct"], 1)
        self.assertEqual(comparison["sustained_quality_cost"], {"baseline": 2, "candidate": 1})
        self.assertTrue(comparison["fewer_at_preserved_quality"])

    def test_supported_is_not_a_worker_assertion_or_an_evidence_review(self):
        p = self.props[0]
        with patch("written_ontology.v1.cards.Deck.next_card", side_effect=AssertionError("Replanned")):
            run = self.draft({0: {}}, responses={p: "true"}, reference={p: Fact(True, ("0",))})
        zero, five, _ = run["checkpoints"]
        self.assertEqual(zero["asserted"], {})
        self.assertEqual(five["recovered"], 1)
        self.assertEqual(five["defensible_recovered"], 0)
        self.assertEqual((five["unreviewed"], five["unreviewed_questions"]), (1, 1))

    def test_truth_does_not_override_reviewer_and_review_does_not_supply_a_vote(self):
        p, q, r = self.props[:3]
        run = self.draft({0: {}, 1: {}, 2: {}}, responses={p: "true", q: "false"},
                         reference={p: Fact(True, ("0",)), q: Fact(False)},
                         reviews={p: Review(("0",), ("internal",), False, False),
                                  q: Review(("1",), ("infer", "ask"), True, True),
                                  r: Review(("2",), ("ask",), True, True)})
        point = run["checkpoints"][1]
        self.assertEqual((point["correct"], point["defensible_recovered"]), (1, 0))
        self.assertEqual((point["unjustified"], point["irrelevant"]), (1, 1))
        self.assertEqual((point["useful_questions"], point["unnecessary_questions"]), (2, 1))
        self.assertEqual(point["missing_responses"], 1)
        self.assertIsNone(run["audit"][r.key(self.owner)]["truth"])

    def test_only_matching_citations_get_support_credit(self):
        p = self.props[0]
        labels = dict(reference={p: Fact(True, ("0", "1"))}, responses={p: "true"},
                      reviews={p: Review(("0", "1"), ("infer", "ask"), True, True)})
        old = self.draft({0: {}}, **labels)
        new = self.draft({0: {"ids": ["1", "0"]}}, **labels)
        self.assertTrue(old["audit"][p.key(self.owner)]["review_mismatch"])
        self.assertEqual(old["checkpoints"][1]["meaningful_recovered"], 0)
        self.assertEqual(new["checkpoints"][1]["meaningful_recovered"], 1)
        with self.assertRaises(ValueError):
            self.draft({0: {}}, reviews={p: Review(("missing",))})

    def test_unseen_frozen_id_stays_in_coverage_and_has_no_assumed_kind(self):
        key = self.props[4].key(self.owner)
        run = self.draft({0: {}}, reference={key: Fact(True, ("2",))},
                         reviews={key: Review(("2",), ("ask",), True, True)})
        self.assertIsNone(run["audit"][key]["kind"])
        self.assertEqual(run["checkpoints"][1]["meaningful"], 1)
        self.assertEqual(run["checkpoints"][1]["missed"], 1)

    def test_wording_only_is_not_a_policy_experiment(self):
        a = self.props[0]
        options = dict(reference={a: Fact(True, ("0",))}, responses={a: "true"},
                       reviews={a: Review(("0",), ("ask",), True, True)})
        old = self.draft({0: {}}, **options)
        new = self.draft({0: dict(question="Does this subject interest you?")}, **options)
        point = compare(old, new)["paired"][1]
        self.assertEqual((point["exercised"], point["verdict"]), (0, "inconclusive"))
