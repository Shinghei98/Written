"""Synthetic post-replay comparisons. No files, models or network."""
from copy import deepcopy
from unittest import TestCase

from compare_concept_replay import compare


def claim(ref, label, *ids, kind="interest"):
    return dict(id=ref, label=label, ids=list(ids), kind=kind, confidence="tentative",
                reason="A synthetic explanation.")


def card(ref, question, *ids, intent="activity_preference"):
    return dict(id=ref, question=question, intent=intent, evidence_ids=list(ids))


class ConceptComparison(TestCase):
    def test_same_wording_does_not_imply_same_support(self):
        old = [claim("A", "  Ｊａｚｚ  ピアノ ", "x", "x", "z")]
        new = [dict(claim("B", "Jazz ピアノ", "x", "y"), confidence="supported", reason="Other")]
        inputs = deepcopy((old, new))
        self.assertEqual(compare(old, new), [
            dict(status="same", old_id="A", new_id="B", shared=1, related=[])])
        self.assertEqual(inputs, (old, new))

    def test_exact_reserved_before_likely_revision_and_duplicate_labels_kept(self):
        old = [claim("a", "Jazz", "x"), claim("b", "Jazz", "y")]
        new = [claim("c", "Latin jazz", "y"), claim("d", "Jazz", "y"), claim("e", "Likes jazz")]
        rows = compare(old, new)
        self.assertEqual([(r["old_id"], r["new_id"], r["status"]) for r in rows],
                         [("a", "e", "changed"), ("b", "d", "same"), (None, "c", "new")])
        self.assertEqual(rows[-1]["related"], ["b"])
        self.assertEqual(rows, compare(old, new[::-1]))

    def test_changed_scope_needs_shared_evidence_and_a_unique_best_candidate(self):
        old = [claim("a", "Ceramics", "x", "y")]
        new = [claim("b", "Glazed ceramics", "x", "y"), claim("c", "Ceramics classes", "y")]
        rows = compare(old, new)
        self.assertEqual(rows[0], dict(status="changed", old_id="a", new_id="b", shared=2, related=[]))
        self.assertEqual(rows[1]["related"], ["a"])
        self.assertEqual([r["status"] for r in compare([claim("a", "Ceramics", "z")], new)],
                         ["previous", "new", "new"])

    def test_ambiguous_split_and_merge_keep_every_original(self):
        left = [claim("a", "Sketching", "x")]
        right = [claim("c", "Outdoor sketching", "x"), claim("b", "Urban sketching", "x")]
        split = compare(left, right)
        self.assertEqual([r["status"] for r in split], ["previous", "new", "new"])
        self.assertEqual(split[0]["related"], ["b", "c"])
        merge = compare(right, left)
        self.assertEqual([r["status"] for r in merge], ["previous", "previous", "new"])
        self.assertEqual(merge[2]["related"], ["b", "c"])

    def test_shared_citations_alone_or_changed_kind_cannot_match(self):
        old = [claim("a", "Listening to jazz", "x", "y")]
        new = [claim("b", "Playing jazz", "x"), claim("c", "Listening to jazz", "x", "y", kind="pattern")]
        rows = compare(old, new)
        self.assertEqual([r["status"] for r in rows], ["previous", "new", "new"])
        self.assertEqual(rows[0]["related"], ["c", "b"])
        self.assertEqual(rows[1]["related"], ["a"])

    def test_questions_use_actual_text_and_retain_action(self):
        old = [card("a", "Do you like ceramics?", "x"), card("b", "Do you like dance?", "y"),
               card("c", "Have you made pottery?", "z", intent="activity_experience")]
        new = [card("d", "Do you enjoy ceramics?", "u"), card("e", "Do you LIKE dance?", "v"),
               card("f", "Have you bought pottery?", "z", intent="activity_experience")]
        rows = compare(old, new, cards=True)
        self.assertEqual([r["status"] for r in rows], ["changed", "same", "previous", "new"])
        self.assertEqual(rows[2]["related"], ["f"])
        self.assertEqual(rows[3]["related"], ["c"])

    def test_places_distinct_symbols_and_question_boilerplate(self):
        for before, after, intent in [
            ("Have you visited York?", "Have you visited New York?", "place_visit"),
            ("Do you like C++?", "Do you like C#?", "concept_preference"),
            ("Do you like printing?", "Do you like painting?", "activity_preference"),
        ]:
            with self.subTest(question=before):
                rows = compare([card("a", before, "x", intent=intent)],
                               [card("b", after, "x", intent=intent)], cards=True)
                self.assertEqual([r["status"] for r in rows], ["previous", "new"])

    def test_empty_inventories_missing_ids_and_duplicates(self):
        self.assertEqual(compare([], []), [])
        row = dict(label="Pottery", kind="interest", ids=[])
        self.assertEqual(compare([row], [row]), [
            dict(status="same", old_id="old-1", new_id="new-1", shared=0, related=[])])
        self.assertEqual(compare([], [row])[0]["status"], "new")
        self.assertEqual(compare([row], [])[0]["status"], "previous")
        with self.assertRaises(ValueError):
            compare([claim("a", "Soup"), claim("a", "Cookies")], [])
