"""Offline end-to-end tests. No participant records, services or model login."""
from unittest import TestCase
from unittest.mock import patch

import compare_four_stage as compare
from test_concept_replay import concept


class FourStage(TestCase):
    def test_alignment_and_judgment_rules(self):
        def row(n, status):
            return dict(number=n, question=f"Question {n}", status=status, new_text="")
        ratings = [dict(row(n, ""), decision=d, cohort="test")
                   for n, d in enumerate(["Keep", "Remove", "Keep", "Remove", "Reword"], 1)]
        old = [row(n, status) for n, status in enumerate(
            ["Same", "Reworded", "Claim only", "No match", "Reworded"], 1)]
        new = [row(n, status) for n, status in enumerate(
            ["Refocused", "Claim only", "Same", "No match", "Reworded"], 1)]
        self.assertEqual([r["change"] for r in compare.grade(ratings, old, new)],
                         ["Lost", "Gained", "Gained", "Both", "Review"])
        with self.assertRaises(ValueError):
            compare.grade(ratings * 2, old, new)
        with self.assertRaises(ValueError):
            compare.grade(ratings, old, new[::-1])

    def test_split_and_absence_preserve_both_sides(self):
        old = [dict(concept("a"), id="o"), dict(concept("b"), id="p")]
        new = [dict(concept("a"), id="n"), dict(concept("a"), id="m")]
        with patch.object(compare, "exact_match", side_effect=[
                {1: (1, "same"), 2: (0, "none")}, {2: (1, "broader")}]):
            rows = compare.compare_claims(old, new, None)
        self.assertEqual([r["status"] for r in rows], ["same", "previous", "refocused"])
        self.assertEqual(rows[2]["new_id"], "m")
        self.assertIn("specific", rows[2]["note"])
