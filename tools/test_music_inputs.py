"""Synthetic import to global evidence tests. No model calls or private data."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import UUID

import direct_claims
import prepare_internal_recall as intake
import run_sol_analysis as sol
import sol_wire
from written_ontology.sol_recall import source_index

OWNER = UUID(int=1)
NOW = "2025-04-12T12:00:00Z"
SOURCES = ("music_library", "apple_music")


def song(title, artist="", **fields):
    return {"owner_id": str(OWNER), "source": "apple_music", "data_type": "library_song",
            "name": title, "creator": artist, **fields}


def unpack_music(data):
    """Independent reader for offline checks. Use only the text actually sent to Sol."""
    if "music" not in data:
        return data
    names = data["music"]["names"]
    evidence, index = list(data["evidence"]), list(data["by_field"])
    for label, *references in names.values():
        index.extend([role, label, *tail] for role, *tail in references)

    def read(key, value):
        if isinstance(value, dict):
            return {k: read(k, v) for k, v in value.items()}
        if type(value) is int:
            if key in ("title", "album", "composer", "artist", "genre"):
                return names[str(value)][0]
            if key in ("date", "last_played", "added", "date_added", "released"):
                day = f"{value:08d}"
                return f"{day[:4]}-{day[4:6]}-{day[6:]}"
        return value

    for table in data["music"]["tables"]:
        for row in table["rows"]:
            cells = list(zip(table["columns"], row, strict=True))
            common = {k: v for k, v in cells if isinstance(k, str)}
            event = common.pop("event")
            for action, values in cells:
                if isinstance(action, str):
                    continue
                facts = dict(common, **dict(zip(action["fields"], values, strict=True)))
                for key in ("resource_type", "same_entry"):
                    if key in action:
                        facts[key] = action[key]
                number = facts.pop("id")
                date = facts[action["date_from"]] if "date_from" in action else facts.pop("date", None)
                evidence.append([number, action["source"], action["action"], read("date", date),
                                 read("context", facts), event])
    return dict(evidence=evidence, by_field=index)


class MusicInputs(TestCase):
    def check_wire(self, job):
        before = deepcopy(job.payload)
        prompt, _ = sol_wire.request(job)
        data = json.loads(prompt.partition(sol_wire.MARKER)[2])
        self.assertEqual(job.payload, before)
        recovered = unpack_music(data)
        for key in ("evidence", "by_field"):
            self.assertCountEqual(recovered[key], before[key])
        return data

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
        self.check_wire(job)
        return job

    def test_actions_share_only_exact_facts_and_keep_original_citations(self):
        fields = dict(title="1984", artist="北", composer="West", genre="Score",
                      album="A Game (Original Soundtrack)", resource_type="songs")
        played = dict(source="music_library", action="Library track", date="2025-04-01",
                      music=fields, event="recording", music_activity=dict(
                          plays=12, skips=0, last_played="2025-04-01", released="2023"))
        like = dict(played, source="apple_music", action="Explicit like", date=None,
                    music_activity=dict(rating="love", value="1"))
        version = dict(played, music=dict(fields, album="A Film", composer="East"))
        playlist = dict(like, music=dict(fields, composer="West & East"), action="Playlist item")
        note = dict(source="youtube", action="Watched", date=None, context="A Game · Channel")
        free = dict(source="apple_music", action="Station", date=None, context="Station title")
        job = direct_claims.investigation([played, note, like, version, playlist, free])
        data = self.check_wire(job)
        self.assertEqual({r[0] for r in data["evidence"]}, {2, 6})
        sets = [[v[0] for h, v in zip(t["columns"], row) if isinstance(h, dict)]
                for t in data["music"]["tables"] for row in t["rows"]]
        self.assertCountEqual(sets, [[1, 3, 5], [4]])
        self.assertEqual(json.dumps(data).count(fields["album"]), 1)
        self.assertIn(["北", ["artist", [1, 3, 4, 5], 12]], data["music"]["names"].values())

    def test_singletons_keep_literal_names_and_dates_without_guessing_an_event(self):
        track = dict(source="apple_music", date="2025-01-01T22:00:00Z", action="Library track",
                     music=dict(title="123", artist="Name", album="Original Score"), event=None)
        data = self.check_wire(direct_claims.investigation([track, dict(track, action="Liked"),
            dict(track, event="other", music=dict(title="First", artist="NAME"))]))
        self.assertEqual(sum(len(t["rows"]) for t in data["music"]["tables"]), 3)
        self.assertIn("First", str(data["music"]["tables"]))
        free = dict(source="apple_music", date=None, action="Station", context="Radio")
        self.assertNotIn("music", self.check_wire(direct_claims.investigation([free])))

    def test_soundtrack_can_still_support_the_work_but_cannot_prove_gameplay(self):
        album = "Cloud Harbor (Original Game Soundtrack)"
        job = self.packet([song("Prologue", "North", extra=dict(album=album)),
                           song("Finale", "South", extra=dict(album=album))])
        data = self.check_wire(job)
        self.assertIn([album, ["album", [1, 2]]], data["music"]["names"].values())
        self.assertIn("Check credits, titles and albums", job.prompt())
        # Supply a synthetic reply against the compact prompt. No model call.
        raw = sol_wire.decode(job, dict(terms=[dict(n=["Cloud Harbor"], c=[
            dict(t="interest_work", s=["Two tracks from the score."], r=[["targeted", 2, 1]]),
            dict(t="game", s=["The score alone is ambiguous."], r=[["targeted", 2, 1]])])]))
        interest, played = sol._validate(job, raw)["items"]
        self.assertEqual(interest["claim"]["ids"], [job.cards[1]["id"], job.cards[0]["id"]])
        self.assertEqual(set(interest["roles"].values()), {"targeted"})
        self.assertEqual(set(played["roles"].values()), {"context"})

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
