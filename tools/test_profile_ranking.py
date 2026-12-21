"""Synthetic cards only. Run with PYTHONPATH=semantic/src python3.12 -m
unittest discover -s tools -p test_profile_ranking.py
"""

from copy import deepcopy
from unittest import TestCase

from profile_ranking import rank_claims


AT = "2026-06-20T12:00:00Z"


def card(n, **fields):
    return dict(id=f"E{n}", event=f"V{n}", date="2026-06", context=f"Example {n}",
                source="photos", action="Saved image") | fields


def claim(key, cards, **fields):
    return dict(id=key, ids=[c["id"] for c in cards], kind="interest", label="Sketching",
                reason="Saved a sketching guide.", confidence="supported",
                area="arts", distinctiveness="low") | fields


def single(cards, **fields):
    return rank_claims([claim("C7", cards, **fields)], {c["id"]: c for c in cards}, AT)[0]


class ProfileRanking(TestCase):
    def test_one_outing_one_vote_across_sources_and_dates(self):
        best = card(1, action="Camera capture", date="2026-06-01")
        cards = [card(i, action="Screenshot", event="V1") for i in range(2, 51)]
        cards += [card(51, source="netflix", event="V1", action="Watched"), best]
        row = single(cards)
        self.assertEqual(row["event_count"], 1)
        self.assertEqual(row["source_count"], 1)
        self.assertEqual(row["sources"], ["netflix", "photos"])
        self.assertEqual(row["ids"], [c["id"] for c in cards])
        self.assertEqual(row["support_score"], single([best])["support_score"])
        self.assertEqual(row["score"], single(cards[::-1])["score"])

    def test_independent_families_add_support_but_mirrors_do_not(self):
        a = card(1, source="apple_music", action="Saved track")
        b = card(2, source="music_library", action="Saved track")
        same = single([a, b])
        self.assertEqual(same["event_count"], 2)
        self.assertEqual(same["source_count"], 1)
        self.assertEqual(same["score"], single([a, dict(b, source="apple_music")])["score"])
        independent = single([a, card(3)])
        self.assertEqual(independent["source_count"], 2)
        self.assertGreater(independent["support_score"], same["support_score"])
        self.assertGreaterEqual(independent["score"] - same["score"], 7)

    def test_unknowns_cannot_create_recurrence_or_breadth(self):
        cards = [card(i, event=None, date=None) for i in range(20)]
        cards.append(card(20, source="netflix", action="Watched", event=None, date=None))
        row = single(cards)
        self.assertEqual((row["event_count"], row["source_count"]), (0, 1))
        self.assertEqual(row["support_score"], single(cards[:1])["support_score"])
        known = card(21)
        self.assertGreater(single([known])["support_score"], row["support_score"])
        self.assertEqual(single([known, *cards])["score"], single([known])["score"])

    def test_actions_recency_and_confidence_affect_support_only_as_observed(self):
        screenshot, watch, save = [
            single([card(1, source=s, action=a)])["support_score"] for s, a in
            [("photos", "Screenshot"), ("netflix", "Watched"), ("photos", "Saved image")]
        ]
        self.assertLess(screenshot, watch)
        self.assertLess(watch, save)
        period = single([card(1, date="2023-06 to 2026-06")])
        self.assertEqual(period["support_score"], single([card(1, date="2023-06")])["support_score"])
        self.assertLess(period["support_score"], save)
        uncertain = single([card(1)], confidence="tentative", reason="The motive remains unclear.")
        self.assertLess(uncertain["support_score"], save)
        self.assertEqual(uncertain["confidence"], "tentative")

    def test_no_display_bonus_without_positive_evidence(self):
        cards = [card(1, source="apple_calendar", action="Cancelled entry"),
                 card(2, source="chatgpt", action="Unverified AI interpretation")]
        row = single(cards, distinctiveness="high")
        self.assertEqual(row["ids"], ["E1", "E2"])
        for field in ("event_count", "source_count", "support_score", "score"):
            self.assertEqual(row[field], 0)

    def test_repetition_saturates_and_sparse_distinctive_claim_remains_visible(self):
        cards = [card(i, source="netflix", action="Watched") for i in range(240)]
        a, b, c, heavy = [single(cards[:n])["support_score"] for n in (1, 2, 3, 240)]
        self.assertLess(a, b)
        self.assertLess(b, c)
        self.assertLess(c - b, b - a)
        self.assertLessEqual(heavy, 72)
        claims = [claim(f"C{i}", cards[i:i+20], area="media") for i in range(0, 240, 20)]
        one = card(300, action="Camera capture")
        sparse = claim("C300", [one], distinctiveness="high", confidence="tentative")
        ranked = rank_claims([*claims, sparse], {c["id"]: c for c in [*cards, one]}, AT)
        self.assertEqual(len(ranked), len(claims) + 1)
        chosen = next(row for row in ranked if row["id"] == sparse["id"])
        self.assertTrue(1 < chosen["rank"] <= 6)
        self.assertEqual(chosen["confidence"], "tentative")
        plain = single([one], confidence="tentative")
        self.assertEqual(chosen["support_score"], plain["support_score"])
        self.assertAlmostEqual(chosen["score"] - plain["score"], 16)

    def test_area_and_family_exposure_affect_display_separately(self):
        a, b = card(1), card(2)
        for c, area in [(card(3), "learning"),
                        (card(3, source="apple_music", action="Saved track"), "arts")]:
            rows = [claim("C1", [a]), claim("C2", [b]), claim("C3", [c], area=area)]
            ranked = rank_claims(rows, {r["id"]: r for r in (a, b, c)}, AT)
            self.assertEqual([r["id"] for r in ranked], ["C1", "C3", "C2"])
            self.assertEqual(len({r["support_score"] for r in ranked}), 1)
            self.assertGreater(ranked[0]["score"], ranked[1]["score"])

    def test_stable_ties_no_feedback_or_text_scoring_and_no_mutation(self):
        a, b = card(1), card(2)
        claims = [claim("C9", [a], label="A", feedback=100), claim("C1", [b], label="Z")]
        index = {"E1": a, "E2": b}
        original = deepcopy((claims, index))
        rows = rank_claims(claims, index, AT)
        self.assertEqual((claims, index), original)
        self.assertEqual([(r["id"], r["rank"]) for r in rows], [("C1", 1), ("C9", 2)])
        self.assertEqual(rows[1]["feedback"], 100)
        self.assertEqual(rows, rank_claims(claims[::-1], dict(reversed(index.items())), AT))
        index["E1"].update(context="Something else", outcome="negative")
        index["E3"] = card(3, source="unrelated")
        self.assertEqual(rows, rank_claims(claims, index, AT))

    def test_invalid_citations_and_duplicate_claim_identity_fail_closed(self):
        a = card(1)
        valid = claim("C1", [a])
        self.assertEqual(rank_claims([], {}, AT), [])
        for ids in ([], ["E2"], ["E1", "E1"]):
            with self.assertRaises(ValueError):
                rank_claims([dict(valid, ids=ids)], {"E1": a}, AT)
        with self.assertRaises(ValueError):
            rank_claims([valid], {"E1": card(2)}, AT)
        with self.assertRaises(ValueError):
            rank_claims([valid, valid], {"E1": a}, AT)
