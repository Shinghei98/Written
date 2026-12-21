from copy import deepcopy
from datetime import date
from unittest import TestCase

import music_affiliations
import music_catalogue
import music_motivation as motivation


def track(i, album="Hills", action="Explicit like", **fields):
    return dict(id=i, source="apple_music", event=i, date="2025-01-10", action=action,
                synthetic=True, owner="one", music=dict(title=i, artist="Sky", album=album, **fields))


def replay(rows, links, works=None):
    return motivation.rank(rows, links, works or {}, as_of=date(2025, 2, 1), controls=True)


class Motivation(TestCase):
    def test_liking_a_song_leaves_room_for_the_song_itself(self):
        result = replay([track("one")], {"artist": ("person", ["one"])})
        shares = result["shares"]["one"]
        self.assertGreater(shares[result["local"]["one"]], shares["artist"])
        self.assertAlmostEqual(sum(shares.values()), 1)
        self.assertEqual(set(result["scores"]), {"artist"})
        score = result["scores"]["artist"]
        self.assertLess(0, score["song_first"])
        self.assertLess(score["song_first"], score["shared_only"])
        self.assertEqual(score["shared_only"], score["full_credit"])

    def test_other_albums_can_support_multiple_motives(self):
        links = {"singer": ("person", ["a", "b"]), "writer": ("person", ["a"]),
                 "style": ("genre", ["a", "b"])}
        together = replay([track("a"), track("b")], links)
        apart = replay([track("a"), track("b", "Rivers")], links)
        self.assertEqual(together["scores"]["singer"]["choices"], 1)
        self.assertEqual(apart["scores"]["singer"]["choices"], 2)
        for term in ("singer", "style"):
            self.assertEqual(together["shares"]["a"][term], together["shares"]["a"]["writer"])
            self.assertGreater(apart["shares"]["a"][term], apart["shares"]["a"]["writer"])

    def test_explicit_work_link_competes_only_on_its_recording(self):
        rows = [track("a"), track("b", "Other")]
        before = deepcopy(rows)
        payload, _ = music_catalogue.catalogue(rows[:1])
        ident = music_affiliations.identity(payload["items"][0], payload["credits"], rows[:1])
        work = dict(name="North Wind", original="", medium="game", relation="theme")
        saved = {ident.recording: music_affiliations.decision("identified", [work])}
        links = {"artist": ("person", ["a", "b"])}
        result = replay(rows, links, saved)
        term, = set(result["scores"]) - {"artist"}
        self.assertEqual(result["scores"][term]["ids"], ["a"])
        self.assertNotIn(term, result["shares"]["b"])
        self.assertEqual(result, replay(rows[::-1], links, saved))
        self.assertEqual(rows, before)
        unknown = {ident.recording: music_affiliations.decision("uncertain")}
        self.assertEqual(replay(rows, links, unknown), replay(rows, links))
        saved[ident.recording] = music_affiliations.decision("identified", [work, dict(work, medium="movie")])
        adapted = replay(rows, links, saved)
        self.assertEqual(adapted["scores"], result["scores"])
        self.assertEqual({link["medium"] for link in adapted["work_links"]}, {"game", "movie"})

    def test_no_repeated_credit_or_summary_vote(self):
        def score(rows):
            return replay(rows, {"k": ("person", [r["id"] for r in rows])})["scores"]["k"]
        one = track("a")
        mirror = dict(one, id="mirror", source="music_library")
        summary = track("z", action="Library artist")
        self.assertEqual(score([one])["song_first"], score([one, mirror, summary])["song_first"])
        self.assertGreater(score([one])["song_first"], score([track("a", action="Recently played")])["song_first"])
        self.assertEqual(score([summary])["choices"], 0)

    def test_negative_does_not_erase_the_album(self):
        dislike = dict(track("a", action="Rating", value="-1"), id="r")
        result = replay([dislike, track("a"), track("b")], {"k": ("group", ["a", "b", "r"])})
        self.assertEqual(set(result["shares"]), {"b"})
        self.assertEqual(len(result["scores"]["k"]["ids"]), 3)

    def test_boundaries(self):
        for row in (dict(track("b"), owner="other"), dict(track("b"), hidden=True),
                    dict(track("b"), revoked=True), dict(track("b"), excluded=True), track("a")):
            with self.assertRaises(ValueError):
                replay([track("a"), row], {})
        with self.assertRaises(ValueError):
            replay([track("a")], {"q": ("genre", ["missing"])})

    def test_fixed_budgets_are_not_eligibility_thresholds(self):
        scores = {k: {"song_first": n} for n, k in enumerate("abcd")}
        labels = dict(a="yes", b="no", c="neutral", d="yes")
        by_budget = motivation.compare(scores, labels, [1, 4])
        self.assertEqual(by_budget[1], dict(kept=["d"], true=1, false_avoided=1,
                                            non_cards_avoided=1, missed=["a"]))
        self.assertEqual(by_budget[4]["missed"], [])
        self.assertEqual(by_budget[4]["false_avoided"], 0)
