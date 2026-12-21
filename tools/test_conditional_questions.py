"""Synthetic question lists only. No worker, model or storage access."""
from copy import deepcopy
import unittest

if __package__:
    from .conditional_questions import linked_details, visible_questions
else:
    from conditional_questions import linked_details, visible_questions


class ConditionalQuestions(unittest.TestCase):
    def setUp(self):
        self.questions = [
            dict(id="trip", question="Have you visited Cloud Bay?", claim_ids=["visit"],
                 inherit_ids=["pier", "harbor"]),
            dict(id="walk", question="Did you hike there?", claim_ids=["hike"],
                 requires_yes="trip"),
            dict(id="trail", question="Did you walk the ridge?", claim_ids=["ridge"],
                 requires_yes="walk"),
            dict(id="meal", question="Do you like soups?", claim_ids=["soup"],
                 inherit_ids=["broth"]),
        ]

    def visible(self, **answers):
        return [q["id"] for q in visible_questions(self.questions, answers)]

    def test_only_the_specific_parent_opens_a_gate(self):
        self.assertEqual(self.visible(), ["trip", "meal"])
        self.assertEqual(self.visible(meal="yes", visit="yes"), ["trip"])
        self.assertEqual(self.visible(trip="yes"), ["walk", "meal"])
        self.assertEqual(self.visible(trip="yes", walk="yes"), ["trail", "meal"])

    def test_no_and_neutral_close_the_branch_and_retire_the_question(self):
        for answer in ("neutral", "no"):
            with self.subTest(answer=answer):
                self.assertEqual(self.visible(trip=answer), ["meal"])
                self.assertEqual(linked_details(self.questions, {"trip": answer}), [])
                self.assertEqual(self.visible(trip="yes", walk=answer), ["meal"])

    def test_stale_child_yes_cannot_open_a_gate_or_pass_on_details(self):
        self.questions[1]["inherit_ids"] = ["landmark"]
        answers = {"trip": "no", "walk": "yes"}
        self.assertEqual(self.visible(**answers), ["meal"])
        self.assertEqual(linked_details(self.questions, answers), [])

    def test_only_explicitly_listed_details_are_linked(self):
        answers = {"trip": "yes", "meal": "yes"}
        self.assertEqual(linked_details(self.questions, answers), [
            dict(claim_id="pier", parent_question_id="trip", status="linked_tentative"),
            dict(claim_id="harbor", parent_question_id="trip", status="linked_tentative"),
            dict(claim_id="broth", parent_question_id="meal", status="linked_tentative"),
        ])

    def test_an_inherited_detail_cannot_answer_another_question(self):
        self.questions[1]["claim_ids"] = ["pier"]
        self.assertEqual(self.visible(trip="yes"), ["walk", "meal"])

    def test_inputs_survive_delivery_and_edits_to_the_result(self):
        answers = {"trip": "yes"}
        original = deepcopy(self.questions)
        visible_questions(self.questions, answers)[0]["claim_ids"].append("extra")
        linked_details(self.questions, answers)
        self.assertEqual(self.questions, original)
        self.assertEqual(answers, {"trip": "yes"})

    def test_unknown_parent_cycle_and_duplicate_question_are_rejected(self):
        for invalid in (dict(requires_yes="missing"), dict(requires_yes="trip"),
                        dict(requires_yes="walk"), dict(id="meal")):
            questions = deepcopy(self.questions)
            questions[0].update(invalid)
            for deliver in (visible_questions, linked_details):
                with self.subTest(invalid=invalid, deliver=deliver.__name__):
                    with self.assertRaises(ValueError):
                        deliver(questions, {"missing": "yes"})

    def test_duplicate_inherited_claim_has_no_unambiguous_parent(self):
        self.questions[-1]["inherit_ids"] = ["pier"]
        with self.assertRaises(ValueError):
            linked_details(self.questions, {"trip": "yes", "meal": "yes"})


class ArtistQuestions(unittest.TestCase):
    def setUp(self):
        self.questions = [
            dict(id="folk", question="Do you like folk?", category="genre", claim_ids=["folk-music"]),
            dict(id="pop", question="Do you like pop?", category="genre", claim_ids=["pop-music"]),
            dict(id="solo", question="Do you like Solo A?", category="artist", artist_type="solo",
                 claim_ids=["artist-a"], requires_yes="folk"),
            dict(id="band", question="Do you like Band B?", category="artist", artist_type="group",
                 claim_ids=["artist-b"], requires_any_yes=["folk", "pop"],
                 auto_verify_ids=["member-b", "bias-b"]),
        ]

    def visible(self, **answers):
        return [q["id"] for q in visible_questions(self.questions, answers)]

    def test_any_supported_genre_opens_the_artist_once(self):
        self.assertEqual(self.visible(), ["folk", "pop"])
        self.assertEqual(self.visible(folk="yes"), ["pop", "solo", "band"])
        self.assertEqual(self.visible(folk="yes", pop="yes"), ["solo", "band"])
        for answer in ("no", "neutral"):
            self.assertEqual(self.visible(folk=answer, pop="yes"), ["band"])
            self.assertEqual(self.visible(folk="yes", pop=answer), ["solo", "band"])
            self.assertEqual(self.visible(folk=answer, pop=answer), [])

    def test_group_yes_is_separate_from_direct_answers_and_inheritance(self):
        self.questions.append(dict(id="city", category="city", question="Did you visit Cloud Bay?",
                                   claim_ids=["visit"], inherit_ids=["pier"]))
        answers = dict(folk="no", pop="yes", band="yes", city="yes")
        original = deepcopy((self.questions, answers))
        self.assertEqual(linked_details(self.questions, answers), [
            dict(claim_id="member-b", parent_question_id="band", status="linked_tentative"),
            dict(claim_id="bias-b", parent_question_id="band", status="linked_tentative"),
            dict(claim_id="pier", parent_question_id="city", status="linked_tentative"),
        ])
        self.assertEqual((self.questions, answers), original)

    def test_legacy_group_links_are_only_context_if_reachable(self):
        for answers in (dict(band="yes"), dict(folk="no", pop="neutral", band="yes"),
                        dict(pop="yes"), dict(pop="yes", band="no"), dict(pop="yes", band="neutral")):
            self.assertEqual(linked_details(self.questions, answers), [])
        self.questions[1]["requires_yes"] = "folk"
        stale = dict(folk="no", pop="yes")
        self.assertEqual(self.visible(**stale), [])
        self.assertEqual(linked_details(self.questions, dict(stale, band="yes")), [])

    def test_two_group_answers_share_a_detail_without_double_verification(self):
        self.questions.append(dict(id="other", question="Do you like Band C?", category="artist",
                                   artist_type="group", claim_ids=["artist-c"], requires_yes="pop",
                                   auto_verify_ids=["member-b", "member-c"]))
        rows = linked_details(self.questions, dict(pop="yes", band="yes", other="yes"))
        self.assertEqual([(r["claim_id"], r["parent_question_id"]) for r in rows],
                         [("member-b", "band"), ("bias-b", "band"), ("member-c", "other")])

    def test_reject_invalid_gates_even_if_the_branch_is_closed(self):
        for invalid in ([], "folk", ["folk", "folk"], ["folk", "missing"], ["solo"], ["band"]):
            with self.subTest(invalid=invalid):
                self.questions[-1]["requires_any_yes"] = invalid
                with self.assertRaises(ValueError):
                    self.visible()
        self.questions[-1]["requires_any_yes"] = ["folk", "pop"]
        self.questions[-1]["requires_yes"] = "folk"
        with self.assertRaises(ValueError):
            self.visible()
        del self.questions[-1]["requires_any_yes"]
        self.questions[-1]["requires_yes"] = "solo"
        with self.assertRaises(ValueError):
            self.visible()

    def test_reject_non_group_or_invalid_detail_associations(self):
        for invalid in (dict(artist_type="solo"), dict(category="genre", requires_any_yes=["folk"]),
                        dict(auto_verify_ids="member-b"), dict(auto_verify_ids=[""]),
                        dict(auto_verify_ids=["artist-b"]), dict(auto_verify_ids=[None])):
            with self.subTest(invalid=invalid):
                deck = deepcopy(self.questions)
                deck[-1].update(invalid)
                with self.assertRaises(ValueError):
                    linked_details(deck, {})


if __name__ == "__main__":
    unittest.main()
