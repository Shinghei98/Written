import copy
import itertools
import unittest

from written_ontology import interview_selection as rules


def card(key, **changes):
    return dict(id=key, question=f"Question {key}?", topic=key, kind="verify",
                parent=None, when=None, p=50, importance=2, coverage=1,
                sources=[key], links=[]) | changes


def link(key, yes=100, no=0):
    return dict(claim=key, yes=yes, no=no)


class InterviewSelection(unittest.TestCase):
    def setUp(self):
        self.cards = [
            card("ever", importance=4),
            card("now", topic="ever", kind="current", parent="ever", when="yes"),
            card("past", topic="ever", kind="depth", parent="now", when="no"),
            card("other", topic="ever", kind="attribution", parent="ever", when="no"),
            card("fresh"),
        ]

    def test_only_explicit_answers_open_the_matching_branch_in_any_input_order(self):
        for cards in itertools.permutations(self.cards):
            cards = list(cards)
            self.assertEqual(set(rules.scores(cards, {})), {"ever", "fresh"})
            self.assertEqual(rules.choose(cards, {}), "ever")
            for vote, want in (("yes", "now"), ("favourite", "now"), ("no", "other")):
                answers = {"ever": vote}
                self.assertEqual(set(rules.scores(cards, answers)), {want, "fresh"})
                self.assertEqual(rules.choose(cards, answers), want)
            self.assertEqual(list(rules.scores(cards, {"ever": "skip"})), ["fresh"])
            self.assertEqual(rules.choose(cards, {"ever": "favourite", "now": "no"}), "past")
            self.assertEqual(rules.choose(cards, {"ever": "yes", "now": "yes"}), "fresh")

    def test_corrected_answer_invalidates_old_path_and_recomputes_without_state(self):
        original = copy.deepcopy(self.cards)
        answers = {"ever": "yes", "now": "no"}
        self.assertEqual(rules.choose(self.cards, answers), "past")
        self.assertEqual(answers, {"ever": "yes", "now": "no"})
        answers["ever"] = "no"
        with self.assertRaises(ValueError):
            rules.choose(self.cards, answers)
        del answers["now"]
        self.assertEqual(rules.choose(self.cards, answers), "other")
        self.assertEqual(rules.choose(self.cards, {}), "ever")
        self.assertEqual(self.cards, original)

    def test_history_order_changes_continuity_but_does_not_close_open_branches(self):
        cards = self.cards + [card("new")]
        first = rules.scores(cards, {"fresh": "skip", "ever": "yes"})
        later = rules.scores(cards, {"ever": "yes", "fresh": "skip"})
        self.assertGreater(first["now"], first["new"])
        self.assertLess(later["now"], later["new"])

    def test_open_with_best_verification_then_allow_other_aims_to_compete(self):
        cards = [card("specific", kind="specificity", importance=5),
                 card("weak", importance=1), card("strong")]
        self.assertEqual(rules.choose(cards, {}), "strong")
        self.assertEqual(rules.tree(cards, limit=1)["id"], "strong")
        self.assertEqual(rules.choose(cards[:1], {}), "specific")
        for vote in ("yes", "no", "skip", "favourite"):
            self.assertEqual(rules.choose(cards, {"strong": vote}), "specific")

    def test_comparison_preserves_review_order_only_for_ties(self):
        a, b = card("a", p=20), card("b", p=80)
        for pair in ([a, b], [b, a]):
            self.assertEqual(rules.choose(pair, {}), pair[0]["id"])
            self.assertEqual(rules.choose(pair + [card("uncertain")], {}), "uncertain")
            self.assertEqual(rules.choose(pair + [card("important", p=20, importance=3)], {}),
                             "important")

    def test_coverage_saturates_and_repeated_sources_do_not_inflate_value(self):
        cards = [card(str(n), coverage=n) for n in (1, 2, 16, 1000000)]
        cards.append(card("repeat", sources=["s"] * 30))
        self.assertEqual(rules.scores(cards, {}),
                         {"1": 2, "2": 2.25, "16": 3, "1000000": 3, "repeat": 2})
        self.assertEqual(rules.choose(cards, {}), "16")

    def test_even_skip_counts_toward_topic_facet_and_source_variety(self):
        cards = [card("seen"), card("same", topic="seen"),
                 card("facet", topic="seen", kind="specificity"),
                 card("source", sources=["seen"]), card("mixed", sources=["seen", "new"])]
        self.assertEqual(rules.scores(cards, {"seen": "skip"}),
                         {"same": 0.8, "facet": 1.5, "source": 1.8, "mixed": 2})

    def test_information_can_break_a_tie_but_cannot_overwhelm_direct_value(self):
        targets = [card(str(i), importance=1) for i in range(30)]
        cards = [card("direct"), card("useful", links=[link(t["id"]) for t in targets]),
                 card("inconsistent", links=[link("0", 99, 99)])] + targets
        ranked = rules.scores(cards, {})
        self.assertEqual(ranked["inconsistent"], ranked["direct"])
        self.assertGreater(ranked["useful"], ranked["direct"])
        self.assertLess(ranked["useful"], 1.5 * ranked["direct"])
        self.assertEqual(rules.choose(cards, {}), "useful")
        self.assertEqual(rules.choose(cards + [card("strong", importance=3)], {}), "strong")

    def test_duplicate_linked_facets_count_only_the_strongest_effect(self):
        cards = [card("one", links=[link("a")]),
                 card("two", links=[link("b", 60, 40), link("a")]),
                 card("a"), card("b", topic="a")]
        ranked = rules.scores(cards, {})
        self.assertEqual(ranked["two"], ranked["one"])
        cards[-1]["kind"] = "extend"
        self.assertEqual(rules.choose(cards, {}), "two")

    def test_links_reorder_candidates_without_answering_or_unlocking_them(self):
        cards = [card("a", links=[link("b", 100, 50)]), card("b", importance=3),
                 card("child", parent="b", when="yes"), card("c")]
        for vote, want in (("yes", "c"), ("favourite", "c"), ("no", "b"), ("skip", "b")):
            ranked = rules.scores(cards, {"a": vote}, limit=2)
            self.assertEqual(set(ranked), {"b", "c"})
            self.assertEqual(ranked["b"], 0.75 if want == "c" else 3)
            self.assertEqual(rules.choose(cards, {"a": vote}, limit=2), want)

    def test_reciprocal_overlap_is_one_hop_and_repeated_evidence_does_not_compound(self):
        cards = [card("a", links=[link("b")]), card("b", links=[link("a"), link("c")]),
                 card("c"), card("d", links=[link("b")])]
        ranked = rules.scores(cards, {"a": "yes"})
        self.assertEqual(ranked["c"], 2)
        self.assertEqual(rules.scores(cards, {"a": "yes", "d": "yes"})["b"], ranked["b"])

    def test_only_open_targets_contribute_information(self):
        cards = self.cards + [card("a", links=[link("now")])]
        for answers in ({}, {"ever": "no"}, {"ever": "skip"}, {"ever": "yes", "now": "no"},
                        {"ever": "yes", "now": "skip"}):
            self.assertEqual(rules.scores(cards, answers)["a"], 2)
        self.assertGreater(rules.scores(cards, {"ever": "yes"})["a"], 2)

    def test_lookahead_uses_only_best_immediate_child_per_outcome_and_available_slots(self):
        cards = [card("direct"), card("gate"), card("first", parent="gate", when="yes")]
        self.assertEqual(rules.choose(cards, {}, limit=1), "direct")
        self.assertEqual(rules.choose(cards, {}, limit=2), "gate")
        self.assertEqual(rules.scores(cards, {})["gate"], 2.25)
        cards.extend([card("second", parent="gate", when="yes"),
                      card("deep", parent="first", when="yes", importance=5)])
        self.assertEqual(rules.scores(cards, {})["gate"], 2.25)
        cards.append(card("alternative", parent="gate", when="no", importance=5))
        self.assertEqual(rules.scores(cards, {})["gate"], 2.5)
        cards[1]["p"] = 75
        yes = rules.scores(cards[:-1], {})["gate"]
        cards[2]["when"] = cards[3]["when"] = "no"
        self.assertGreater(yes, rules.scores(cards[:-1], {})["gate"])

    def test_duplicate_prompts_earn_no_branch_bonus_and_cannot_be_reasked(self):
        cards = [card("a", links=[link("c")]),
                 card("b", question="  QUESTION   A ?  ", parent="a", when="yes"),
                 card("c", question="“question a”？")]
        self.assertEqual(rules.scores(cards, {})["a"], 2)
        for vote in ("yes", "no", "skip", "favourite"):
            self.assertIsNone(rules.choose(cards, {"a": vote}))
            with self.assertRaises(ValueError):
                rules.choose(cards, {"a": vote, "c": "yes"})

    def test_tree_matches_live_reranking_on_every_path_without_exposing_metadata(self):
        def check(node, answers, limit):
            key = rules.choose(self.cards, answers, limit=limit)
            if key is None:
                self.assertIsNone(node)
                return
            self.assertEqual(set(node), {"id", "yes", "no", "skip"})
            self.assertEqual(node["id"], key)
            for vote in ("yes", "no", "skip", "favourite"):
                check(node["yes" if vote == "favourite" else vote], answers | {key: vote}, limit)

        for limit in range(4):
            check(rules.tree(self.cards, limit=limit), {}, limit)

    def test_default_eight_slots_include_skips_and_never_pad_an_empty_deck(self):
        cards = [card(str(i)) for i in range(9)]
        answers = {}
        for i in range(8):
            self.assertEqual(rules.choose(cards, answers), str(i))
            answers[str(i)] = "skip"
        self.assertIsNone(rules.choose(cards, answers))
        self.assertEqual(rules.choose(cards, answers, limit=9), "8")
        self.assertIsNone(rules.choose([], {}))
        self.assertIsNone(rules.tree([]))

    def test_invalid_graphs_are_rejected_even_outside_display_horizon(self):
        root = card("root")
        for extra in ([root], [card("a", parent="x", when="yes")],
                      [card("a", parent="a", when="yes")],
                      [card("a", parent="b", when="yes"), card("b", parent="a", when="no")],
                      [card("a", when="yes")], [card("a", parent="root")],
                      [card("a", parent="root", when="skip")], [card("a", kind="current")]):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                rules.choose([root] + extra, {}, limit=0)

    def test_reject_invalid_card_and_link_fields(self):
        for bad in (None, {}, card(" "), card("a", question=" "), card("a", topic=""),
                    card("a", kind="unknown"), card("a", p=True), card("a", p=0), card("a", p=100),
                    card("a", importance=6), card("a", coverage=0), card("a", coverage=True),
                    card("a", sources=[]), card("a", sources=[" "]), card("a", sources="s"),
                    card("a", links=[link("a")]), card("a", links=[link("missing")]),
                    card("a", links=[link("b"), link("b")]), card("a", links=[{}]),
                    card("a", links=[link("b", True, 0)]), card("a", links=[link("b", 1, 101)])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rules.scores([card("b"), bad], {})

    def test_reject_inconsistent_histories_and_invalid_limits(self):
        for answers in (None, [], {"unknown": "yes"}, {"ever": True}, {"ever": "maybe"},
                        {"now": "yes", "ever": "yes"}, {"ever": "skip", "other": "no"},
                        {"ever": "favourite", "other": "yes"}, {"ever": "yes", "past": "yes"}):
            with self.subTest(answers=answers), self.assertRaises(ValueError):
                rules.choose(self.cards, answers)
        for limit in (-1, True, 1.5, 4):
            with self.assertRaises(ValueError):
                rules.tree(self.cards, limit=limit)
            if limit != 4:
                with self.assertRaises(ValueError):
                    rules.choose(self.cards, {}, limit=limit)


if __name__ == "__main__":
    unittest.main()
