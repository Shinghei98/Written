"""Synthetic, offline checks for the private ranking pass."""

import copy
import json
import unittest

from written_ontology.model_v0.scoring import score_candidates

AS_OF = "2026-10-20"


def card(n, **changes):
    row = {
        "id": f"E{n}",
        "stable_id": f"stable-{n}",
        "event": f"event-{n}",
        "source": "photos",
        "action": "Camera capture",
        "context": f"Subject {n}",
        "date": "2026-10",
    }
    return row | changes


def claim(cards, **changes):
    row = {
        "id": "C1",
        "ids": [c["id"] for c in cards],
        "label": "Field sketching",
        "reason": "Review",
        "sources": sorted({c["source"] for c in cards}),
        "confidence": "supported",
        "kind": "interest",
        "score": 41,
    }
    return row | changes


def single(cards, **changes):
    return score_candidates([claim(cards, **changes)], cards, as_of=AS_OF)[0]


class ModelV0ScoringTests(unittest.TestCase):
    def test_one_outing_one_vote_across_providers_and_actions(self):
        a = card(1, action="Screenshot", event="outing")
        b = card(2, source="personal_photos", event="outing")
        cards = [a, b] + [card(i, event="outing") for i in range(3, 24)]
        result = single(cards)
        for field in ("support_score", "importance_score"):
            self.assertEqual(result[field], single([b])[field])
        self.assertEqual(result["features"]["independent_events"], 1)
        self.assertEqual(result["features"]["action_types"], 2)
        self.assertEqual(result["features"]["source_families"], 1)
        self.assertEqual(result["features"]["source_count"], 2)
        self.assertEqual(len(result["ids"]), len(cards))
        votes = [v for src in result["contributions"] for v in src["votes"]]
        self.assertEqual(len(votes), 1)
        self.assertEqual(votes[0]["event"], "outing")
        self.assertEqual(votes[0]["action"], "Camera capture")
        self.assertEqual(votes[0]["weight"], 0.65)

    def test_related_sources_share_one_saturation_curve(self):
        a = card(1, source="apple_music", action="Library track")
        b = card(2, source="music_library", action="Library track")
        self.assertEqual(
            single([a, b])["support_score"],
            single([a, dict(b, source="apple_music")])["support_score"],
        )
        self.assertEqual(single([a, b])["features"]["source_families"], 1)
        mirrored = dict(b, source="photos", event=a["event"], action="Screenshot")
        self.assertEqual(
            single([a, mirrored])["support_score"], single([a])["support_score"]
        )
        self.assertEqual(single([a, mirrored])["features"]["source_families"], 1)
        self.assertEqual(
            single([a, dict(mirrored, event="independent")])["features"][
                "source_families"
            ],
            2,
        )

    def test_unknown_events_and_dates_do_not_create_repetition(self):
        cards = [card(i, event=None, date=None) for i in range(10)]
        result = single(cards)
        features = result["features"]
        self.assertEqual(features["unknown_event_count"], 10)
        self.assertEqual(features["independent_events"], 0)
        self.assertIsNone(features["months_since_latest"])
        self.assertIsNone(features["span_months"])
        self.assertIsNone(features["family_event_share"])
        self.assertIsNone(features["action_rarity"])
        self.assertEqual(result["support_score"], single(cards[:1])["support_score"])
        self.assertEqual(
            single([card(20), *cards])["support_score"],
            single([card(20)])["support_score"],
        )

    def test_recency_with_day_month_timestamp_and_future_plan(self):
        old = card(1, date="2023-10-20")
        current = card(2, date="2026-10-10T08:04:03.000Z")
        self.assertLess(
            single([old])["support_score"], single([current])["support_score"]
        )
        self.assertEqual(single([old, current])["features"]["span_months"], 36)
        self.assertEqual(single([card(1)])["features"]["months_since_latest"], 0)
        future = card(
            3, source="apple_calendar", action="Future plan", date="2026-10-21"
        )
        self.assertIsNone(single([future])["features"]["months_since_latest"])
        cancelled = dict(future, action="Cancelled entry")
        self.assertEqual(single([cancelled], kind="experience")["importance_score"], 0)

    def test_action_strength_and_tentative_confidence(self):
        scores = [
            single([card(1, action=a)])["support_score"]
            for a in ("Screenshot", "Watched", "Saved image")
        ]
        self.assertLess(scores[0], scores[1])
        self.assertLess(scores[1], scores[2])
        cards = [card(1)]
        tentative = single(cards, confidence="tentative")
        self.assertLess(tentative["support_score"], single(cards)["support_score"])
        self.assertEqual(tentative["confidence"], "tentative")
        one_off = single(cards, kind="experience")
        self.assertEqual(one_off["support_score"], single(cards)["support_score"])
        self.assertGreater(
            one_off["importance_score"], single(cards)["importance_score"]
        )

    def test_rarity_uses_only_available_events_and_never_raises_support(self):
        a = card(1, action="Saved image", context=" Drawing  set ")
        cards = [
            a,
            card(2, context="drawing SET"),
            card(3),
            card(4),
            dict(a, id="E5", stable_id="stable-5"),
        ]
        row = score_candidates([claim([a])], cards, as_of=AS_OF)[0]
        self.assertEqual(row["features"]["family_event_share"], 0.25)
        self.assertEqual(row["features"]["action_rarity"], 0.75)
        self.assertEqual(row["features"]["mean_context_events"], 2)
        self.assertEqual(row["support_score"], single([a])["support_score"])
        self.assertGreater(row["importance_score"], single([a])["importance_score"])

    def test_diminishing_returns_and_display_space_for_a_sparse_source(self):
        cards = [card(i, source="netflix", action="Watched") for i in range(120)]
        first, second, third, full = (
            single(cards[:n])["support_score"] for n in (1, 2, 3, 120)
        )
        self.assertLess(first, second)
        self.assertLess(second, third)
        self.assertLess(third - second, second - first)
        self.assertLessEqual(full, 72)
        claims = [claim(cards[i : i + 10], id=f"C{i}") for i in range(0, 120, 10)]
        rare = card(999)
        weak = card(1000, source="personal_photos", action="Screenshot")
        claims.extend(
            [claim([rare], id="rare"), claim([weak], id="weak", confidence="tentative")]
        )
        ranked = score_candidates(claims, [rare, weak, *cards], as_of=AS_OF)
        self.assertNotEqual(ranked[0]["id"], "rare")
        self.assertIn("rare", [r["id"] for r in ranked[:5]])
        self.assertEqual(ranked[-1]["id"], "weak")
        self.assertTrue(
            all(0.6 <= r["features"]["display_factor"] <= 1 for r in ranked)
        )
        self.assertEqual([r["rank"] for r in ranked], list(range(1, 15)))
        self.assertEqual({r["id"] for r in ranked}, {c["id"] for c in claims})

    def test_shared_spotify_policy_excludes_unauthored_playlist_items(self):
        item = card(1, source="spotify", action="Playlist item")
        result = single([item], kind="experience")
        self.assertEqual(result["features"]["counted_votes"], 0)
        self.assertEqual(result["importance_score"], 0)
        self.assertEqual(result["support_score"], 0)
        self.assertEqual(result["ids"], ["E1"])
        saved = dict(card(10), source="spotify", action="Saved track")
        items = [
            dict(card(n), source="spotify", action="Playlist item") for n in range(4)
        ]
        with_playlist = score_candidates([claim([saved])], [saved, *items], as_of=AS_OF)
        self.assertEqual(with_playlist, [single([saved])])
        for action, weight in [
            ("Top track", 0.78),
            ("Saved track", 0.60),
            ("Top artist", 0.55),
            ("Followed artist", 0.55),
            ("Saved album", 0.55),
        ]:
            row = single([dict(item, action=action)])
            self.assertEqual(row["features"]["strongest_action_weight"], weight)

    def test_citation_tie_break_survives_reassigned_claim_ids(self):
        cards = [card(i) for i in range(20)]

        def ordered(ids):
            rows = [claim([c], id=f"C{i:03}") for c, i in zip(cards, ids)]
            return [r["ids"] for r in score_candidates(rows, cards, as_of=AS_OF)]

        self.assertEqual(ordered(range(20)), ordered(reversed(range(20))))

    def test_deterministic_and_blind_to_previous_score_and_text(self):
        cards = [card(2), card(1)]
        rows = [
            claim(cards, id="C2"),
            claim(cards, score=100, label="Other", reason="Unrelated"),
        ]
        original = copy.deepcopy((cards, rows))
        ranked = score_candidates(rows, cards, as_of=AS_OF)
        self.assertEqual((cards, rows), original)
        self.assertEqual(ranked, score_candidates(rows[::-1], cards[::-1], as_of=AS_OF))
        self.assertEqual(json.loads(json.dumps(ranked, allow_nan=False)), ranked)
        self.assertEqual([r["id"] for r in ranked], ["C1", "C2"])
        self.assertEqual(ranked[0]["importance_score"], ranked[1]["importance_score"])
        for k, v in rows[1].items():
            self.assertEqual(ranked[0][k], v)

    def test_rejects_ambiguous_and_unavailable_citations(self):
        c = card(1)
        for ids, evidence in [
            ([], [c]),
            (["E1"] * 2, [c]),
            (["E2"], [c]),
            (["E1"], [c, c]),
        ]:
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                score_candidates([claim([c], ids=ids)], evidence, as_of=AS_OF)
