"""Synthetic import to global evidence tests. No model calls or private data."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import UUID

import direct_claims
import prepare_internal_recall as intake
from written_ontology.sol_recall import source_index

OWNER = UUID(int=1)
NOW = "2025-04-12T12:00:00Z"
SOURCES = ("music_library", "apple_music")


def song(title, artist="", **fields):
    return {"owner_id": str(OWNER), "source": "apple_music", "data_type": "library_song",
            "name": title, "creator": artist, **fields}


class MusicInputs(TestCase):
    def packet(self, rows):
        folder = Path(self.enterContext(TemporaryDirectory()))
        (folder / "key").write_bytes(b"fictional-music-test-key")
        links = [dict(owner_id=str(OWNER), source=s, active=True) for s in SOURCES]
        (folder / "inputs").write_text(json.dumps(dict(owner_id=str(OWNER), at=NOW,
                                                      connections=links, records=rows)))
        (folder / "consent").write_text(json.dumps(dict(owner_id=str(OWNER), build="80",
            schema=intake.IMPORT_SCHEMA, purpose="private_profile_evaluation")))
        intake.prepare(owner_id=str(OWNER), sources=SOURCES, snapshot=folder/"inputs",
                       consent=folder/"consent", key=folder/"key", output=folder/"out", incremental=True)
        cards = list(source_index(folder/"out").values())
        job = direct_claims.investigation(cards)
        self.assertEqual(job.task, "fusion")
        self.assertEqual(set(job.payload), {"evidence", "by_field"})
        return job

    def test_repeated_or_delimited_fields_preserve_public_identity(self):
        album = song("Winter", "Winter", data_type="library_album")
        track = song("Split · title", "A · B", detail="Sea; Live",
                     extra="album=Sea; Live;composer=J. Grove;genres=Folk")
        job = self.packet([album,track])
        self.assertCountEqual([(r[2], r[4]) for r in job.payload["evidence"]], [
            ("Library album", dict(title="Winter",artist="Winter")),
            ("Library track", dict(title="Split · title",artist="A · B",composer="J. Grove",
                                   album="Sea; Live",genre="Folk"))])

    def test_absent_artist_does_not_turn_an_album_or_composer_into_a_performer(self):
        track = song("Rivers",source="music_library",extra="album=Ice;composer=Ada Stone")
        job = self.packet([track, song("Snow",detail="White",extra="album=White")])
        self.assertCountEqual([r[4] for r in job.payload["evidence"]],
                              [dict(title="Rivers",album="Ice",composer="Ada Stone"),
                               dict(title="Snow",album="White")])

    def test_mirrored_self_titled_track_has_one_observation_and_retains_both_sources(self):
        first = song("Ocean · Light", "Ocean · Light", extra="album=Island;composer=Norah Stone")
        second = dict(first, source="music_library", extra="album=Island")
        job = self.packet([first,second])
        card, = job.cards
        self.assertEqual(card["source"], "music_library")
        self.assertEqual(card["mirror"]["source"], "apple_music")
        row, = job.payload["evidence"]
        self.assertEqual(row[4]["same_entry"], dict(source="apple_music", composer="Norah Stone"))

    def test_missing_artists_do_not_collapse_same_titled_songs_by_different_composers(self):
        job = self.packet([song("Evening", extra="composer=Studio A"),
                           song("Evening", extra="composer=Studio B")])
        self.assertCountEqual([r[4] for r in job.payload["evidence"]],
                              [dict(title="Evening",composer="Studio A"),dict(title="Evening",composer="Studio B")])

    def test_explicit_like_stays_with_its_song_and_has_no_curator_or_private_fields(self):
        row = song("Paper", "Ink", item_id="private-key",
                   extra="album=Sketch;composer=M. Rain;isrc=USABC2400001")
        job = self.packet([row, song("",data_type="rating",item_id="private-key",extra={"value":1}),
                           song("Paper","Ink",data_type="playlist_item",detail="private list")])
        self.assertCountEqual([r[2] for r in job.payload["evidence"]],["Library track","Explicit like","Playlist item"])
        self.assertEqual({(r[4]["title"], r[4]["artist"]) for r in job.payload["evidence"]}, {("Paper", "Ink")})
        self.assertNotIn("private", str(job.cards))
        self.assertNotIn("USABC2400001", job.prompt())

    def test_typed_music_only_bypasses_legacy_word_and_length_filter(self):
        long_title = "A long scene " * 50
        track = song("Disease", "North", detail="identifier 123-45-6789 example@invalid.net",
                     extra="album=Sand;composer=Sea;artwork=https://private.invalid")
        rows = [track, song(long_title,"Clouds",source="music_library"),
                song("Removed",revoked=True),song("Hidden",extra="excluded=true"),
                song("Simulated",origin="synthetic"), song("Unknown",source="steam"),
                dict(source="apple_music",owner_id=str(OWNER),action="Saved",context="Disease hidden"),
                song("Disease playlist","private curator",data_type="library_playlist")]
        job = self.packet(rows)
        self.assertEqual(len(job.cards), 2)
        self.assertCountEqual([r[4]["title"] for r in job.payload["evidence"]], ["Disease",long_title.strip()])
        for token in ("123-45-6789", "invalid.net", "private", "hidden", "Simulated"):
            self.assertNotIn(token, str(job.cards))
        legacy, _ = intake._records(dict(records=rows), OWNER, set(SOURCES), b"fictional-test-key",
                                    NOW, False, internal=False)
        self.assertEqual(legacy, [])
