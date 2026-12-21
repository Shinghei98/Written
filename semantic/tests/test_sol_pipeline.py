"""Invented records and scripted model outputs. No network or user data."""

import unittest

from written_ontology import sol_pipeline as pipeline
from written_ontology.sol_evidence import prepare


def card(id_, source="amazon", event=None):
    return dict(id=id_, source=source, date="2026-03", action="Ordered" if source == "amazon" else "Library track",
                context=f"Printmaking block {id_}", event=event)


def claim(*ids):
    return dict(label="Printmaking supplies", kind="experience", confidence="supported",
                reason="Ordered relief printing materials. Use remains unknown.", ids=list(ids))


class SolPipelineTests(unittest.TestCase):
    def test_deny_by_default_and_minimize(self):
        record = dict(source="amazon", data_type="purchased_product", name="Linocut kit",
                      item_id="123-4567890-1234567|1234567890", extra={"ordered": "2025-07-03"})
        snap = dict(connections=["amazon", "photos", "health"], records=[
            record, dict(record, name="other", synthetic=True), dict(record, excluded=True, name="private"),
            dict(record, source="health"), dict(record, source="photos", data_type="photo_label"),
            dict(record, name="an@example.test"), dict(record, name="private", extra={"excluded": True}),
            dict(record, source="prime_video", data_type="watchlist")])
        key = b"z"*32
        self.assertEqual(prepare(snap, {}, key)[0], [])
        grants = {s: "owner_private_sol" for s in ("amazon", "health", "photos", "prime_video")}
        cards, groups, _ = prepare(snap, grants, key)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["date"], "2025-07")
        self.assertNotIn("4567890", str(cards))
        self.assertEqual(cards, prepare(snap, grants, key)[0])
        self.assertEqual(groups, [[cards[0]["id"]]])
        self.assertNotEqual(cards[0]["id"], prepare(snap, grants, b"y"*32)[0][0]["id"])

    def test_same_episode_and_diminishing_returns(self):
        index = {str(i): card(str(i), event=f"order{i}") for i in range(100)}
        def ranked(ids):
            return pipeline.rank(claim(*ids), index, "2026-12")
        one, two, many = (ranked(list(index)[:i]) for i in (1, 2, 100))
        self.assertGreater(two["score"], one["score"])
        self.assertLessEqual(many["score"], 72)
        sparse = dict(one, label="Something else", sources=["other"])
        self.assertIn("Something else", [c["label"] for c in pipeline._rank_order([many, sparse])])
        for row in index.values():
            row.update(event="one outing", source="photos", action="On-device aggregate image label")
        self.assertEqual(ranked(index)["event_count"], 1)
        self.assertEqual(ranked(index)["score"], ranked(["0"])["score"])

    def test_likes_stay_distinct_without_inventing_sessions(self):
        song = dict(source="apple_music", item_id="t", name="Cut Paper", creator="Moss House",
                    data_type="library_song", extra={"catalog_id": "112233", "album": "Slate"})
        like = dict(source="apple_music", item_id="t", data_type="rating", detail="liked",
                    name="", extra={"value": 1})
        snapshot = dict(connections=["apple_music"], records=[
            song, like, dict(song, data_type="recently_played"), dict(song, data_type="recommendation"),
            dict(song, data_type="library_song", extra={"catalog_id": "112233", "album": "Slate"}),
        ])
        cards, _, _ = prepare(snapshot, {"apple_music": "owner_private_sol"}, b"q"*32)
        self.assertCountEqual([c["action"] for c in cards], ["Library track", "Explicit like", "Recently played"])
        index = {c["id"]: c for c in cards}
        result = pipeline.rank(claim(*index), index, "2026-05")
        self.assertEqual(result["event_count"], 0)
        liked = next(c for c in cards if c["action"] == "Explicit like")
        self.assertEqual(result["score"], pipeline.rank(claim(liked["id"]), index, "2026-05")["score"])
