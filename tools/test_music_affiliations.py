"""Synthetic, offline tests of recording identity and explicit public corrections."""
from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import music_affiliations as links
import music_catalogue as music
import music_motivation


REFERENCE = "https://credits.example.org/fictional-source"
THEME = dict(name="Hidden Bay", original="隠れ湾", medium="game", relation="theme")
LICENSE = dict(name="Harbour", original="", medium="movie", relation="licensed")


def song(title="River", artist="North Lights", composer="A. Stone", **values):
    return dict(id="synthetic", source="apple_music", action="Library track", event="one",
                date="2025-03-01", owner="fixture", synthetic=True,
                music=dict(title=title, artist=artist, album="Sea", composer=composer), **values)


def identify(row):
    catalogue, _ = music.catalogue([row])
    item, = catalogue["items"]
    return links.identity(item, catalogue["credits"], [row])


class Affiliations(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Offline only")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = links.Catalogue(self.root)

    def test_decisions_keep_distinct_credits_and_uncertainty(self):
        works = [THEME, LICENSE, dict(THEME, medium="movie")]
        self.assertEqual(links.decision("identified", works)["works"], works)
        for status in ("none_known", "uncertain"):
            self.assertEqual(links.decision(status), dict(status=status, works=[]))
            with self.assertRaises(ValueError):
                links.decision(status, works)
        with self.assertRaises(ValueError):
            links.decision("identified")
        for invalid in (THEME, dict(THEME, relation="licensed"),
                        dict(THEME, medium="podcast"), dict(THEME, relation="fan_edit"),
                        dict(THEME, name=""), dict(THEME, private="owner"), None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                links.decision("identified", [THEME, invalid])

    def test_same_recording_across_editions_and_different_credits(self):
        first = song(isrc="GBBBB2400001")
        other = song("River (Remastered)", mirror=first)
        self.assertEqual(identify(first).recording, identify(other).recording)
        self.assertNotEqual(identify(first).recording, identify(dict(first, isrc="GBBBB2400002")).recording)
        self.assertNotIn(first["isrc"], str(identify(first)))

    def test_alternate_apple_id_cannot_transfer_a_license_between_recordings(self):
        main = song(isrc="GBBBB2400001", catalog_id="123456789")
        self.store.correct(identify(main), links.decision("identified", [LICENSE]), reference=REFERENCE)
        apple = identify(song(catalog_id=main["catalog_id"]))
        different = identify(dict(main, isrc="GBBBB2400002"))
        self.assertEqual(self.store.lookup({1: apple})[1]["works"], [LICENSE])
        self.assertFalse(self.store.lookup({1: different}))

    def test_composition_requires_a_matching_writer_and_excludes_licensed_use(self):
        original = identify(song())
        cover = identify(song("River (Live)", "Other"))
        unrelated = identify(song("River", "Another", "New Writer"))
        self.assertNotEqual(original.recording, cover.recording)
        self.assertEqual(original.composition, cover.composition)
        for missing in ("", "anonymous", "unknown", "Traditional"):
            self.assertFalse(identify(song(composer=missing)).composition)
        self.store.correct(original, links.decision("identified", [THEME]), reference=REFERENCE)
        self.assertEqual(self.store.lookup({2: cover})[2]["via"], "composition")
        self.assertFalse(self.store.lookup({3: unrelated}))
        self.store.correct(original, links.decision("identified", [LICENSE]), reference=REFERENCE)
        self.assertFalse(self.store.lookup({2: cover}))

    def test_conflicting_composition_credits_leave_another_performance_unresolved(self):
        first, second, third = [identify(song(artist=artist)) for artist in ("A", "B", "C")]
        self.store.correct(first, links.decision("identified", [THEME]), reference=REFERENCE)
        self.store.correct(second, links.decision("identified", [dict(THEME, name="West")]), reference=REFERENCE)
        self.assertEqual(set(self.store.lookup({1:first, 2:second, 3:third})), {1, 2})

    def test_only_explicit_corrections_survive_a_restart(self):
        first, second = identify(song()), identify(song("Snow"))
        self.assertFalse(self.store.lookup({1:first, 2:second}))
        self.assertFalse(self.store.path.exists())
        with self.assertRaisesRegex(ValueError, "public-source-required"):
            self.store.correct(first, links.decision("uncertain"), reference="no swipe")
        self.store.correct(first, links.decision("identified", [THEME]), reference=REFERENCE)
        # A pre-existing machine row is ignored before its payload is interpreted.
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("INSERT INTO links(recording,answer,origin,revision) VALUES (?,?,?,0)",
                       (second.recording, "stale reply", "obsolete-reader"))
        reopened = links.Catalogue(self.root)
        self.assertEqual(reopened.revision, 1)
        self.assertEqual(set(reopened.lookup({1:first, 2:second})), {1})
        reopened.correct(first, links.decision("uncertain"), reference=REFERENCE)
        self.assertEqual(reopened.revision, 2)
        self.assertEqual(self.store.lookup({1:first})[1]["status"], "uncertain")
        self.assertEqual(self.store.path.stat().st_mode & 0o077, 0)
        for private in (b"Library track", b"2025-03-01", b"North Lights", b"River"):
            self.assertNotIn(private, self.store.path.read_bytes())

    def test_ranking_only_reads_the_supplied_frozen_credits(self):
        card = song()
        ident = identify(card)
        self.store.correct(ident, links.decision("identified", [THEME]), reference=REFERENCE)
        frozen = self.store.lookup({ident.recording: ident})

        def rank(index):
            return music_motivation.rank([card], {}, index, as_of=date(2025, 4, 1))

        self.assertEqual(rank({})["work_links"], [])
        link, = rank(frozen)["work_links"]
        self.assertEqual((link["name"], link["ids"]), (THEME["name"], [card["id"]]))
        with self.assertRaises(ValueError):
            rank(self.store)
        with self.assertRaises(ValueError):
            rank({ident.recording: dict(frozen[ident.recording], revision=0, origin="obsolete-reader")})
