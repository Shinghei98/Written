import copy
import unittest

from written_ontology import anchor_selection as rules


def estimate(qid, *links, p=50):
    return dict(id=qid, p=p, links=[dict(claim=c, yes=y, no=n) for c, y, n in links])


class AnchorSelection(unittest.TestCase):
    def setUp(self):
        self.questions = ["A", "B", "C"]
        self.weights = {"X": 1, "Y": 1, "Z": 1}
        # A is valuable across two uncertain claims. An answer of no leaves
        # both uncertain. B only clarifies X, C concerns an independent Z.
        self.estimates = [
            estimate("A", ("X", 100, 50), ("Y", 100, 50)),
            estimate("B", ("X", 90, 10)),
            estimate("C", ("Z", 20, 80)),
        ]
        self.plan = rules.build_plan(self.questions, self.weights, self.estimates)

    def test_distinct_reach_beats_single_larger_link(self):
        self.assertEqual(self.plan["A"][0], dict(claim="X", gain=311, yes=1000, no=0))
        self.assertEqual(self.plan["B"][0]["gain"], 531)
        self.assertEqual(self.plan["C"][0]["gain"], 278)
        self.assertEqual(rules.choose(self.plan, {}), "A")
        weighted = rules.build_plan(self.questions, dict(self.weights, Z=3), self.estimates)
        self.assertEqual(rules.choose(weighted, {}), "C")

    def test_adapt_without_promoting_or_mutating_claims(self):
        original = copy.deepcopy(self.plan)
        for answer, want in (("yes", "C"), ("favourite", "C"), ("no", "B"), ("skip", "B")):
            self.assertEqual(rules.choose(self.plan, {"A": answer}), want)
        self.assertIsNone(rules.choose(self.plan, {"A": "yes", "C": "no"}))
        self.assertEqual(rules.choose(self.plan, {"A": "no", "B": "no"}), "C")
        self.assertIsNone(rules.choose(self.plan, {"A": "skip"}, limit=1))
        self.assertEqual(self.plan, original)

    def test_suppress_a_question_explained_by_the_previous_answer(self):
        rows = [estimate("A", ("B", 100, 50), ("Y", 100, 50)), estimate("B", ("X", 90, 10))]
        plan = rules.build_plan(["A", "B"], dict(self.weights, B=1), rows)
        self.assertIsNone(rules.choose(plan, {"A": "yes"}))
        self.assertEqual(rules.choose(plan, {"A": "no"}), "B")
        self.assertEqual(rules.choose(plan, {"A": "skip"}), "B")

    def test_tree_is_private_bounded_and_has_only_eligible_ids(self):
        tree = rules.tree(self.plan, 2)
        self.assertEqual(tree["id"], "A")
        for branch, qid in (("yes", "C"), ("no", "B"), ("skip", "B")):
            self.assertEqual(tree[branch], dict(id=qid, yes=None, no=None, skip=None))
        self.assertIsNone(rules.tree({}, 3))
        self.assertIsNone(rules.tree(self.plan, 0))
        self.assertEqual(rules.shortlist(self.plan), ["A", "C"])
        self.assertEqual(rules.shortlist(self.plan, limit=1), ["A"])

    def test_partial_overlap_reduces_gain_without_treating_an_estimate_as_truth(self):
        rows = [estimate("A", ("X", 90, 10)), estimate("B", ("X", 90, 10)),
                estimate("C", ("X", 80, 20))]
        plan = rules.build_plan(self.questions, self.weights, rows)
        # 46.9% remaining uncertainty leaves B above the cutoff and C below it.
        self.assertEqual(rules.choose(plan, {"A": "no"}), "B")
        self.assertIsNone(rules.choose(plan, {"A": "no", "B": "skip"}))
        self.assertEqual(rules.choose(plan, {"A": "skip", "B": "skip"}), "C")
        self.assertEqual(rules.shortlist(plan), ["A", "B"])

    def test_declines_weak_irrelevant_or_certain_questions_without_padding(self):
        for row in [estimate("A"), estimate("A", ("Y", 80, 80)),
                    estimate("A", ("Y", 55, 45)), estimate("A", ("X", 0, 100), p=0),
                    estimate("A", ("X", 100, 0), p=100)]:
            plan = rules.build_plan(self.questions, self.weights, [row])
            self.assertIsNone(rules.choose(plan, {}))
            self.assertEqual(rules.shortlist(plan), [])
            self.assertIsNone(rules.tree(plan))

    def test_skip_unlike_no_does_not_settle_exact_target(self):
        rows = [estimate("A", ("X", 100, 0)), estimate("B", ("A", 90, 10))]
        plan = rules.build_plan(["A", "B"], {"X": 1, "A": 1}, rows)
        self.assertEqual(rules.choose(plan, {"A": "skip"}), "B")
        for answer in ("no", "yes", "favourite"):
            self.assertIsNone(rules.choose(plan, {"A": answer}))

    def test_reviewed_order_breaks_ties_and_model_cannot_inflate_reach(self):
        rows = [estimate("B", ("X", 0, 100)), estimate("A", ("X", 100, 0))]
        self.assertEqual(rules.shortlist(rules.build_plan(self.questions, self.weights, rows)), ["A"])
        self.assertEqual(rules.shortlist(rules.build_plan(["B", "A"], self.weights, rows)), ["B"])
        with self.assertRaises(ValueError):
            rules.build_plan(self.questions, self.weights, [estimate("A", ("X", 0, 100), ("X", 0, 100))])

    def test_last_candidate_wins_only_when_all_its_links_count(self):
        questions = [f"Q{i}" for i in range(1024)]
        weights = {f"C{i}": 1 for i in range(3072)}
        estimates = [estimate(q, (f"C{i}", 100, 0)) for i, q in enumerate(questions)]
        # Each early question scores one bit. The last question earns only
        # one millibit per link but reaches 2,048 distinct other claims.
        estimates.append(estimate("last", *((f"C{i}", 52, 48) for i in range(1024, 3072))))
        plan = rules.build_plan(questions + ["last"], weights, estimates)
        self.assertEqual(len(plan), 1025)
        self.assertEqual(len(plan["last"]), 2048)
        self.assertEqual(plan["last"][-1]["claim"], "C3071")
        self.assertEqual(rules.choose(plan, {}), "last")
        self.assertEqual(rules.shortlist(plan), ["last", *questions[:7]])
        tree = rules.tree(plan)
        self.assertEqual(tree["id"], "last")
        self.assertEqual(tree["yes"]["id"], "Q0")
        self.assertEqual(tree["yes"]["skip"]["id"], "Q1")
        self.assertIsNone(tree["yes"]["skip"]["no"])

    def test_reject_invalid_links_even_at_the_end_of_a_large_graph(self):
        keys = {f"C{i}": 1 for i in range(512)}
        links = [(k, 90, 10) for k in keys]
        for invalid in [("C0", 90, 10), ("unknown", 90, 10), ("C511", 90, 101)]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                rules.build_plan(["A"], keys, [estimate("A", *links[:-1], invalid)])

    def test_explicit_offline_order_can_include_the_entire_reviewed_menu(self):
        questions = [f"Q{i}" for i in range(200)]
        weights = {f"C{i}": 1 for i in range(len(questions))}
        rows = [estimate(q, (f"C{i}", 90, 10)) for i, q in enumerate(questions)]
        plan = rules.build_plan(questions, weights, rows)
        self.assertEqual(rules.shortlist(plan, limit=len(questions)), questions)
        self.assertEqual(rules.choose(plan, {q: "skip" for q in questions[:-1]},
                                      limit=len(questions)), questions[-1])

    def test_reject_untrusted_or_unbound_estimates(self):
        a, b, _ = self.estimates
        for rows in (
            None, {}, [None], [a, a], [estimate("missing")], [a | {"p": True}],
            [a | {"p": 101}], [a | {"p": -1}], [a | {"p": 50.0}], [a | {"id": ["A"]}],
            [estimate("A", ("not-reviewed", 100, 0))], [estimate("B", ("B", 80, 20))],
            [estimate("A", ("X", None, 0))], [estimate("A", ("X", 0, float("nan")))],
            [b | {"links": [{}]}], [b | {"label": "leak"}], [b | {"links": [{"claim": "X"}]}],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                rules.build_plan(self.questions, self.weights | {"B": 1}, rows)
        for weights in ({"X": True}, {"X": 4}, {"X": 0}, {"X": 1.0}, {"": 1}):
            with self.assertRaises(ValueError):
                rules.build_plan(["A"], weights, [])
        with self.assertRaises(ValueError):
            rules.build_plan(["A", "A"], self.weights, [])

    def test_reject_invalid_responses_and_unbounded_tree(self):
        for answers in ({"X": "yes"}, {"A": False}, {"A": "shortlist"}, {"B": "unknown"}):
            with self.assertRaises(ValueError):
                rules.choose(self.plan, answers)
        for limit in (-1, True, 1.5, 4, 100):
            with self.assertRaises(ValueError):
                rules.tree(self.plan, limit)
        for limit in (-1, True, 1.5):
            with self.assertRaises(ValueError):
                rules.choose(self.plan, {}, limit=limit)
            with self.assertRaises(ValueError):
                rules.shortlist(self.plan, limit=limit)
