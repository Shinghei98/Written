"""Music stays in the global evidence inventory. No standalone reader or catalogue inference."""
from unittest import TestCase
from unittest.mock import patch

import direct_claims
import live_card_policy as policy
import music_catalogue as music
import run_sol_analysis as sol
from test_composition_contract import packet, finding


def song(n, action="Explicit like", title="River", artist="North Lights", event=None):
    return dict(id=f"m{n}", source="apple_music", action=action, date="2025-04-01",
                event=event or title, context=f"{title} · {artist} · album=Sea · composer=A. Stone · plays=100")


class Catalogue(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))

    def select(self, records, *findings):
        data, _ = packet(records, *findings)
        return policy.select(data, owner="fixture")

    def test_music_no_longer_has_a_reader_or_a_second_set_of_ids(self):
        records = [song(n, action) for n, action in enumerate(
            ["Explicit like", "Playlist item", "Recently played", "Playlist addition"], 1)]
        records.append(song(5, title="Other", artist="Western Clouds"))
        review = direct_claims.investigation(records)
        self.assertEqual(set(review.payload), {"evidence"})
        self.assertEqual(review.payload["evidence"], sol._rows(records))
        self.assertFalse(hasattr(music, "jobs"))
        for old in ("discover", "music"):
            with self.assertRaises(sol.AnalysisError):
                sol.Job(old, {}, records, sol.VISION)
        with self.assertRaises(ValueError):
            sol._validate(review, dict(music=dict(work=[], genre=[], group=[])))
        group = finding("group","North Lights",1,2,3,4)
        act, = self.select(records, group)["questions"]
        self.assertEqual(act["evidence_ids"], ["m1","m2","m3","m4"])

    def test_foreign_credits_merge_across_sources_once(self):
        records = [song(1, artist="Mira Han"),dict(song(2,title="South",artist="한미라"),source="music_library")]
        for refs in ((1,2),(2,1)):
            artist, = self.select(records, *(finding("solo","Mira Han",n,original="한미라") for n in refs))["questions"]
            self.assertEqual(artist["question"], "Do you like Mira Han (한미라)?")
            self.assertCountEqual(artist["evidence_ids"], ["m1","m2"])
            self.assertNotIn("additional_reviews", artist)

    def test_no_catalogue_override_can_authorize_an_unrelated_public_identity(self):
        for kind in ("solo","group","interest_work"):
            item = finding(kind, "Imaginary Sky", 1)
            self.assertFalse(self.select([song(1)], item)["questions"])
            self.assertEqual(sol._validate(direct_claims.investigation([song(1)]),
                dict(findings=[dict(item, catalogue_link=True)]))["rejected"], {"finding-shape":1})

    def test_music_does_not_establish_gameplay_and_styles_do_not_gate_artists(self):
        records = [song(1,title="Harbour Theme"),song(2,title="Rain")]
        review = self.select(records, finding("game","Harbour",1),
                             finding("genre","Jazz",1,2),
                             finding("group","North Lights",1,2,parent="Jazz"))
        artist, = review["questions"]
        self.assertEqual(artist["subject"], "North Lights")
        self.assertNotIn("requires_yes", artist)
        self.assertTrue(any(r["form"]=="genre" and not r["selected"] for r in review["ontology"]["rows"]))

    def test_recurring_actions_are_separate_from_credit_grouping(self):
        records = [song(1), song(2, "Playlist item"),song(3, "Recently played")]
        self.assertEqual(music.catalogue(records)[1], [[1,2,3]])
        review = direct_claims.investigation(records)
        self.assertEqual([r[2] for r in review.payload["evidence"]], [r["action"] for r in records])
        self.assertEqual({r[-1] for r in review.payload["evidence"]}, {1})

    def test_conflicting_identifiers_or_composers_are_not_merged(self):
        rows = [dict(song(1), isrc="GBBBB2400001"),dict(song(2), isrc="GBBBB2400002")]
        self.assertEqual(len(music.catalogue(rows)[1]),2)
        typed = [dict(c, music=dict(title="River",artist="",composer=c["id"])) for c in rows]
        for c in typed:
            del c["isrc"]
        self.assertEqual(len(music.catalogue(typed)[1]),2)

    def test_mirror_and_ambiguous_edition(self):
        rating = dict(song(1), context="River · North Lights · liked · value=1")
        track = dict(song(2, "Library track"), source="music_library",
                     original_context="River · North Lights · album=Sea", mirror=song(3))
        payload, groups = music.catalogue([rating, track])
        self.assertEqual(groups, [[1, 2]])
        self.assertIn(["c","A. Stone"], payload["credits"])
        different = dict(song(4), context="River · North Lights · album=Cliffs")
        self.assertEqual(len(music.catalogue([rating, track, different])[1]), 3)
        detail = dict(song(5), context="River · North Lights · Sea; Live · album=Sea · genres=Jazz")
        self.assertEqual(music.metadata(detail)[4], "Sea; Live")
