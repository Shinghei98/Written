"""Synthetic evidence for contextual interpretation, scoring and feedback."""

from datetime import date
import unittest

from written_ontology.v1 import Packet, Proposition, Store, composition, diagnosticity, evaluation, scoring
from written_ontology.v1.claims import digest


def observation(key, action="Watched", event="first", source="video"):
    return dict(id=key, event=event, source=source, action=action, date="2030-04",
                context="Synthetic observation " + key, owner="reader", synthetic=True)


class Diagnosticity(unittest.TestCase):
    def test_access_exposure_and_summaries_cannot_multiply_choices(self):
        for actions, relationship in [
            (["Ordered", "Booked"], "experience"),
            (["Top artist", "Top track"], "interest"),
            (["Played", "Played"], "interest"),
            (["Top track", "Searched"], "interest"),
        ]:
            rows = [observation(str(i), a, str(i)) for i,a in enumerate(actions)]
            result = diagnosticity.evaluate(rows, "work", relationship,
                    "played" if relationship == "experience" else "",
                    readings={r["id"]: "targeted" for r in rows})
            self.assertEqual(result["outcome"], "ask", actions)

    def test_relevance_is_separate_from_proving_the_action(self):
        records = [observation("one", "Attended")]
        for tier, motive, expected in (("independent","duty","exclude"),
                                       ("independent","necessity","exclude"),
                                       ("subordinate","practice","internal"),
                                       ("independent","experience","ask")):
            scope = diagnosticity.scope(tier, motive, "high", relationship="experience")
            decision = diagnosticity.evaluate(records,"event","experience","attended",scope=scope)
            self.assertEqual(decision["outcome"], expected)

    def test_action_only_distinguishes_what_was_watched_from_taste_or_participation(self):
        rows = [observation("film")]
        watched = diagnosticity.evaluate(rows, "work", "experience", "watched")
        self.assertEqual(watched["method"], "action_only")
        self.assertEqual((watched["verdict"], watched["strength"]), ("ask", "strong"))
        self.assertEqual(watched["rule"], "distinctive_action")
        for kind, relation, action in (("work", "interest", ""), ("activity", "experience", "tried")):
            result = diagnosticity.evaluate(rows, kind, relation, action)
            self.assertEqual((result["verdict"], result["strength"]), ("ask", "weak"))
        follow = [observation("artist", "Followed")]
        for kind, strength in (("person", "strong"), ("concept", "weak")):
            result = diagnosticity.evaluate(follow, kind, "interest")
            self.assertEqual((result["verdict"], result["strength"]), ("ask", strength))

    def test_single_selective_action_and_rival_explanation(self):
        row = observation("search", "Searched")

        def assess(**dimensions):
            result = diagnosticity.evaluate([row], "concept", "interest",
                                            readings={"search": "diagnostic"}, dimensions=dimensions)
            return result["verdict"], result["rule"]

        self.assertEqual(assess(), ("ask", "distinctive_action"))
        self.assertEqual(assess(rival="high"), ("ask", "competing_explanation"))
        self.assertEqual(assess(specificity="low"), ("ask", "low_specificity"))

    def test_convergence_requires_independent_choices(self):
        first = observation("a", "Searched")
        for event, expected in (("first", "moderate"), (None, "moderate"), ("later", "strong")):
            with self.subTest(event=event):
                second = observation("b", "Saved image", event, "photos")
                result = diagnosticity.evaluate([first, second], "concept", "interest",
                                                readings={"a": "targeted", "b": "targeted"})
                self.assertEqual(result["strength"], expected)
                self.assertEqual((result["verdict"], result["outcome"]), ("ask", "ask"))
        views = [observation(str(i), event=str(i)) for i in range(50)]
        for batch in (views[:1], views):
            result = diagnosticity.evaluate(batch, "concept", "interest")
            self.assertEqual((result["verdict"], result["strength"]), ("ask", "weak"))

    def test_different_playback_labels_alone_do_not_establish_choice(self):
        rows = [observation("a", "Viewed"), observation("b", "Watched", "later")]
        for role, expected in (("indirect", "weak"), ("targeted", "moderate"), ("diagnostic", "strong")):
            result = diagnosticity.evaluate(rows, "concept", "interest",
                                             readings={"a":"indirect", "b":role})
            self.assertEqual((result["outcome"], result["strength"]), ("ask", expected))
        # Two independent indirect clues can converge when one involves a choice.
        rows[1]["action"] = "Bookmark"
        result = diagnosticity.evaluate(rows, "concept", "interest",
                                         readings={"a":"indirect", "b":"indirect"})
        self.assertEqual((result["outcome"], result["strength"]), ("ask", "moderate"))

    def test_one_positive_role_suffices_regardless_of_grade_or_episode(self):
        records = [observation("a", event=None)]
        scope = diagnosticity.scope("independent", "unclear", "low", relationship="interest",
                                    signal="contextual")
        for role in diagnosticity.ROLES:
            with self.subTest(role=role):
                result = diagnosticity.evaluate(records, "concept", "interest", scope=scope,
                    readings={"a": role}, survives=False,
                    dimensions={"independence":"low", "specificity":"low", "rival":"high"})
                expected = "internal" if role in ("against", "context") else "ask"
                self.assertEqual((result["outcome"], result["strength"]), (expected, "weak"))
        self.assertEqual(diagnosticity.evaluate([], "person", "interest")["verdict"], "insufficient")

    def test_each_modifier_needs_an_exact_positive_citation_without_a_strength_gate(self):
        data = [observation("base"), observation("child", event=None)]
        proof = dict(base="history", qualifiers=[dict(text="maritime", ids=["child"])])
        decision = dict(form="specialty", subject="maritime history", parents=["history"],
                        composition=proof, dimensions={"rival":"high"}, survives=False)
        for role in diagnosticity.ROLES:
            result = composition.assess(decision, [], data, {"base":"diagnostic", "child":role})
            self.assertEqual(result.hold, role in ("against", "context"))
        missing = composition.assess(decision, [], data[:1], {"base":"diagnostic"})
        self.assertTrue(missing.hold)
        self.assertEqual(missing.rule, "invalid_distinction")

    def test_cancellation_opposes_only_the_corresponding_experience(self):
        rows = [observation("booking", "Booking recorded", source="calendar"),
                observation("cancel", "Cancelled entry", source="calendar"),
                observation("log", "Logged activity", "later", "tracker")]
        readings = {r["id"]: "diagnostic" for r in rows}
        tried = diagnosticity.evaluate(rows, "activity", "experience", "tried", readings=readings)
        self.assertEqual(tried["roles"], {"booking": "context", "cancel": "against", "log": "diagnostic"})
        self.assertEqual(tried["rule"], "competing_explanation")
        interest = diagnosticity.evaluate(rows, "activity", "interest", readings=readings)
        self.assertEqual(interest["roles"]["cancel"], "context")
        self.assertEqual(interest["roles"]["booking"], "diagnostic")

    def test_persistent_distinct_choices_never_bypass_confirmation(self):
        records = [dict(observation("a", "Bookmark"), date="2030-04-03"),
                   dict(observation("b", "Searched", "other"), date="2030-04-20")]
        evidence = dict(independence="high", specificity="high", commitment="high",
                        rival="low", persistence="high", diversity="high")
        for relationship, action in (("experience", "tried"), ("interest", "")):
            with self.subTest(relationship=relationship):
                decision = diagnosticity.evaluate(records, "activity", relationship, action,
                    dimensions=evidence, readings={"a": "targeted", "b": "targeted"}, survives=True)
                self.assertEqual(decision["strength"], "strong")
                self.assertEqual((decision["verdict"], decision["outcome"]), ("ask", "ask"))


class ReviewedScore(unittest.TestCase):
    def test_retained_context_cannot_vote_or_reenter_via_a_parent(self):
        for scope,expected in (("incidental","exclude"), ("detail","internal")):
            key = self.store.record(self.packet, self.interest, ["view"],
                scope=scope, readings={"view":"diagnostic"}, reason="Context test")
            row = self.scores()[key]
            self.assertEqual(row["diagnosticity"]["outcome"], expected)
            self.assertFalse(row["direct_signals"])
            self.assertFalse(self.store.interest_support("reader", "film")["evidence"])
            with self.assertRaises(ValueError):
                self.store.record(self.packet, self.interest, ["view"], scope=scope,
                    question="Do you like this?", value="Ask", reason="Check")

    def setUp(self):
        self.store = self.enterContext(Store(synthetic=True))
        self.store.register("film", "work", "Tidal Almanac")
        self.watched = Proposition("film", "experience", "watched")
        self.interest = Proposition("film", "interest")
        rows = [observation("view"), observation("copy", "Screenshot", source="photos"),
                observation("note", "Unverified AI interpretation", "other", "conversation")]
        self.packet = Packet("reader", "offline", rows, synthetic=True,
                             allowed_sources={"video", "photos", "conversation"})

    def record(self, claim, readings=None, ids=("view",)):
        return self.store.record(self.packet, claim, ids, readings=readings, reason="Synthetic review")

    def scores(self, **options):
        rows = scoring.rank(self.store, "reader", as_of=date(2030, 5, 1), **options)
        return {r["receipt"]: r for r in rows}

    def test_readings_bind_to_citations_even_inside_the_same_packet(self):
        for readings in ({}, {"copy": "diagnostic"}, {"view": "context", "copy": "context"},
                         {"view": "unknown"}, ["view"]):
            with self.subTest(readings=readings), self.assertRaises(ValueError):
                self.record(self.interest, readings)
        self.assertFalse(self.store.review("reader"))

    def test_private_assessments_are_separate_and_reject_feedback(self):
        receipt = self.record(self.watched, {"view": "diagnostic"})
        self.record(self.interest, {"view": "context"})
        def review():
            return evaluation.blind_review(self.store, [self.packet], as_of=date(2030, 5, 1))
        cases, seal = review()
        self.assertEqual(seal["cases_sha256"], digest(cases))
        self.assertEqual([case["id"] for case in cases], sorted(seal["predictions"]))
        for case in cases:
            self.assertEqual(set(case), {"id","term","kind","relationship","action","evidence"})
            self.assertEqual([e["id"] for e in case["evidence"]], ["view"])
        self.assertEqual({r["verdict"] for r in seal["predictions"].values()},
                         {"ask","insufficient"})
        self.assertEqual(review(), (cases, seal))
        self.store.respond("reader", receipt, "true", event_id="answer")
        with self.assertRaises(ValueError):
            review()

    def test_revised_interpretation_preserves_the_original_prediction(self):
        old = self.record(self.interest)
        original = self.scores(freeze=True)[old]
        self.assertEqual(original["diagnosticity"]["method"], "action_only")
        reviewed = self.record(self.interest, {"view": "targeted"})
        middle = self.scores(freeze=True)[reviewed]
        new = self.record(self.interest, {"view": "diagnostic"})
        self.assertEqual(len({old, reviewed, new}), 3)
        revised = self.scores(freeze=True)[new]
        self.assertEqual(revised["diagnosticity"]["method"], "contextual")
        self.assertEqual(revised["diagnosticity"]["verdict"], "ask")
        self.assertEqual(revised["diagnosticity"]["strength"], "strong")
        self.assertIsNone(revised["answer"])
        self.assertLess(original["support"], middle["support"])
        self.assertLess(middle["support"], revised["support"])
        self.assertEqual(scoring.prediction(self.store, "reader", old)["diagnosticity"],
                         original["diagnosticity"])

    def test_nonvoting_roles_remain_inspectable_and_cannot_train(self):
        readings = {"view": "context", "copy": "against", "note": "diagnostic"}
        receipt = self.record(self.interest, readings, list(readings))
        row = self.scores(freeze=True)[receipt]
        self.assertEqual(row["diagnosticity"]["roles"], dict(readings, note="context"))
        self.assertEqual(row["diagnosticity"]["verdict"], "insufficient")
        self.assertEqual(row["support"], 0)
        self.assertFalse(row["contributions"])
        self.assertFalse(row["direct_signals"])
        self.store.respond("reader", receipt, "true", event_id="answer")
        self.assertFalse(scoring.fit(self.store, {"reader": ()}).adjustments)

    def test_feedback_learns_the_reviewed_action_without_training_preference(self):
        receipt = self.record(self.watched, {"view": "diagnostic", "copy": "context"}, ["view", "copy"])
        preference = self.record(self.interest, {"view": "targeted"})
        before = self.scores(freeze=True)
        vote, = before[receipt]["contributions"]
        self.assertEqual(vote["id"], "view")
        self.assertFalse(scoring.fit(self.store, {"reader": ()}).adjustments)
        self.store.respond("reader", receipt, "true", event_id="confirm")
        weights = scoring.fit(self.store, {"reader": ()})
        self.assertIn("experience:watched:target:work:action:" + digest(["video", "Watched"]),
                      weights.adjustments)
        self.assertIn("experience:watched:role:diagnostic", weights.adjustments)
        self.assertNotIn("experience:watched:role:context", weights.adjustments)
        after = self.scores(weights=weights)
        self.assertEqual(before[preference]["support"], after[preference]["support"])
