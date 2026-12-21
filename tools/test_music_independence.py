from collections import Counter
from copy import deepcopy
from unittest import TestCase

from evaluate_music_independence import evaluate
from music_independence import draft, release_keys, rescore
from written_ontology.v1 import scoring


def track(event, title, artist="North", album="Day", action="Library track"):
    return dict(event=event, source="apple_music", action=action,
                music=dict(title=title, artist=artist, album=album))


class Independence(TestCase):
    def test_album_unites_different_credits_while_preserving_actions(self):
        rows = [track("a", "Day", "Various", "", "Library album"),
                track("b", "Sun"), track("c", "Cloud", "West"),
                track("d", "Sun", album="", action="Explicit like"),
                track("e", "Rain", album="Night")]
        saved = deepcopy(rows)
        keys = release_keys(rows)
        self.assertEqual(len({keys[k] for k in "abcd"}), 1)
        self.assertNotEqual(keys["a"], keys["e"])
        self.assertEqual(rows, saved)
        self.assertEqual(keys, release_keys(reversed(rows)))

    def test_ambiguous_tracks_cannot_bridge_editions(self):
        rows = [track("a", "Sun"), track("b", "Sun", album="Night"),
                track("c", "Sun", album="", action="Explicit like"),
                track("d", "Rain"), track("d", "Rain", album="Night"),
                track(None, "Cloud"), track("f", "Other", "West"),
                track("g", "North", action="Library artist")]
        keys = release_keys(rows)
        self.assertEqual(set(keys), {"a", "b", "f"})
        self.assertEqual(len(set(keys.values())), 3)

    def test_distinct_album_credits_do_not_merge_on_same_title(self):
        rows = [track("a", "Day", "West", "", "Library album"),
                track("b", "Day", "North", "", "Library album"),
                track("c", "Sun"), track("d", "Cloud", "West")]
        keys = release_keys(rows)
        self.assertNotEqual(keys["a"], keys["b"])
        self.assertEqual(keys["c"], keys["b"])
        self.assertEqual(keys["d"], keys["a"])

    def test_summary_cannot_boost_rank_when_we_merge_votes(self):
        weights = scoring.Weights(True)
        votes = [dict(event=event, id=str(i), source="apple_music", action="play",
                      path=[], features={}, scope="interest", family="music", strength=strength)
                 for i, (event, strength) in enumerate([("a", .22), ("b", .21), (None, .26)])]
        row = dict(key="k", receipt="r", label="Artist", claim=dict(relationship="interest"),
                   confidence="supported", answer=None)
        base = scoring._score(row, votes, weights)
        self.assertEqual(rescore(base, votes, weights, {})["importance"], base["importance"])
        alt = rescore(base, votes, weights, {"a": "one", "b": "one"})
        self.assertEqual(alt["episodes"], 1)
        self.assertEqual(alt["sources"], base["sources"])
        self.assertLess(alt["importance"], base["importance"])

    def test_overlapping_top_picks_appear_once_and_both_can_be_scored(self):
        ranked = list(range(100))
        for other in (ranked, ranked[::-1], ranked[10:] + ranked[:10]):
            deck = draft(ranked, other, seed="test")
            self.assertEqual(deck, draft(ranked, other, seed="test"))
            self.assertEqual(Counter(dict(deck).values()), dict(baseline=25, revised=25, explore=10))
            self.assertTrue(all(dict(deck)[k] != "explore" for k in ranked[:25] + other[:25]))
        for invalid in (ranked[:-1], [1] * 100, ranked[1:] + [100]):
            with self.assertRaises(ValueError):
                draft(ranked, invalid, seed="test")
        with self.assertRaises(ValueError):
            draft(ranked[:59], ranked[:59], seed="test")

    def test_score_the_two_rankings_not_the_draft_credits(self):
        orders = dict(group=dict(baseline=list("abcde"), revised=list("acbed"), n=2))
        arms = dict(a="revised", b="baseline", c="baseline", d="revised", e="explore")
        labels = dict(a="yes", b="neutral", c="no", d="yes", e="no")
        score = evaluate(orders, arms, labels)
        self.assertEqual(score["baseline"], dict(yes=1, neutral=1))
        self.assertEqual(score["revised"], dict(yes=1, no=1))
        self.assertEqual(score["shared"], dict(yes=1))
        self.assertEqual(score["extra"], dict(yes=1))
        self.assertEqual(score["explore"], dict(no=1))
        self.assertEqual(score["all"], dict(yes=2, no=2, neutral=1))
        for invalid in (dict(labels, a="skip"), dict(labels, z="no"), {"a": "yes"}):
            with self.assertRaises(ValueError):
                evaluate(orders, arms, invalid)
