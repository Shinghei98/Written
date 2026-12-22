"""Synthetic, offline checks of the global observation projection."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import UUID

from written_ontology.observation_rows import packet, photo_context, rows
from prepare_internal_recall import IMPORT_SCHEMA, prepare
from written_ontology.sol_recall import source_index


class ObservationRows(TestCase):
    def test_index_preserves_sparse_actions_and_counts_each_track_once(self):
        track = dict(source="apple_music", date=None, action="Played", music=dict(artist="North"),
                     event="track", music_activity=dict(plays=9))
        cards = [track, dict(source="amazon", action="Ordered", date=None, context="Sketchbook"),
                 dict(track, action="Liked", music_activity=dict(plays=6)),
                 dict(track, music=dict(artist="NORTH"), event="other", music_activity=dict(plays=5))]
        view = packet(cards)
        self.assertEqual(sorted(view["evidence"]), rows(cards))
        self.assertEqual([r[0] for r in view["evidence"]], [2,1,3,4])
        self.assertEqual(view["by_field"], [["artist", "North", [1,3,4], 14]])
        self.assertNotIn("track", json.dumps(view))

    def test_channel_hints_do_not_create_shared_events_or_rewrite_original_text(self):
        watch = dict(source="youtube", action="Watched", date=None, context="A · Channel")
        cards = [watch, dict(watch, action="Subscribed", context="Channel"),
                 dict(watch, context="Isolated video")]
        view = packet(cards)
        self.assertEqual(view["by_field"], [["channel hint", "Channel", [1,2]]])
        self.assertEqual(sorted(view["evidence"]), rows(cards))
        self.assertTrue(all(row[-1] is None for row in view["evidence"]))

    def test_timeline_preserves_orders_episodes_and_distinct_undated_events(self):
        order = dict(source="amazon", action="Ordered", date="2025-01-02",
                     context="Paper", event="order-id")
        reminder = dict(source="apple_calendar", action="Saved", date="2025-01-03",
                        context="Class · Place=Gallery")
        cards = [order, dict(order, event="next-order", context="Ink"),
                 dict(order, context="Brush"), reminder,
                 dict(reminder, source="google_calendar", date="2025-01-01"),
                 dict(reminder, source="photos", date="2025-01-02", context="Print"),
                 dict(reminder, source="chatgpt", date=None, context="a", action="said", event="first"),
                 dict(reminder, source="chatgpt", date=None, context="b", action="said", event="second"),
                 dict(reminder, source="chatgpt", date=None, context="c", action="plan", event="first")]
        view = packet(cards)
        self.assertEqual(view["by_field"], [["Place hint", "Gallery", [4, 5]]])
        self.assertEqual(sorted(view["evidence"]), rows(cards))
        self.assertEqual([r[0] for r in view["evidence"]], [1, 3, 2, 7, 9, 8, 5, 6, 4])

    def test_local_numbers_preserve_distinct_actions_and_shared_events(self):
        saved = dict(id="private-entry", stable_id="private-stable", source="netflix",
                     action="Saved to list", date=None, context="Low Tide", event="private-outing")
        cards = [saved, dict(saved, action="Watched", date="2024-03-05"),
                 dict(saved, source="claude", action="said", event=None, context="I prefer drafts."),
                 dict(saved, source="claude", action="draft", event="another", date="2024-03")]
        self.assertEqual(rows(cards), [
            [1, "netflix", "Saved to list", None, "Low Tide", 1],
            [2, "netflix", "Watched", "2024-03-05", "Low Tide", 1],
            [3, "claude", "said", None, "I prefer drafts.", None],
            [4, "claude", "draft", "2024-03", "Low Tide", 2],
        ])

    def test_full_personality_report_is_one_attributed_row_for_each_provider(self):
        for provider in ("chatgpt", "gemini", "claude"):
            card = dict(source=provider, action="Unverified AI interpretation", date=None,
                        context="Possibly a hobby. " * 1000 + "Asked for feedback.")
            expected = [[1, provider, "Unverified AI interpretation", None, card["context"], None]]
            self.assertEqual(packet([card])["evidence"], expected)
            self.assertEqual(rows([card]), expected)

    def test_frames_use_only_visible_observations_named_places_and_permitted_ocr(self):
        metadata = dict(city="Clay Harbour", created="2024-07-10T15:30:00Z", time_zone="UTC",
                        nearby=["Gallery", "Pier"], venue="Workshop", venue_distance_m=30, favourite=False)
        scan = dict(kind="screenshot", image="private.jpg",
                    metadata=dict(metadata, latitude=33, longitude=-7, user_id="private", caption="old claim"),
                    ocr=["石", "Person@example.test", "access code 1234", "Gallery"])
        card = dict(photo=True, source="photos", action="Screenshot", date="2024-07-10",
                    context="Gallery poster", event="private", scan=scan, image_sha256="private")
        before = deepcopy(card)
        result = rows([card, dict(card, scan=dict(scan, ocr=[])), dict(card, scan=dict(scan, ocr=None))])
        self.assertEqual(result[0][4], dict(observation="Gallery poster", kind="screenshot",
                                            metadata=metadata, ocr=["石", "Gallery"]))
        self.assertEqual(photo_context(dict(card, context="")), dict(result[0][4], observation=""))
        self.assertEqual(result[1][4]["ocr"], [])
        self.assertIsNone(result[2][4]["ocr"])
        self.assertEqual([r[5] for r in result], [1, 1, 1])
        self.assertEqual(card, before)

    def music(self, records):
        owner = str(UUID(int=1))
        root = Path(self.enterContext(TemporaryDirectory()))
        (root/"key").write_bytes(b"Synthetic music test key")
        sources = {"apple_music", "music_library"}
        snapshot = dict(owner_id=owner, at="2025-05-14T08:00:00Z",
                        connections=[dict(owner_id=owner, source=s, active=True) for s in sorted(sources)],
                        records=[dict(r, owner_id=owner) for r in records])
        (root/"snapshot").write_text(json.dumps(snapshot))
        (root/"consent").write_text(json.dumps(dict(schema=IMPORT_SCHEMA, owner_id=owner,
                                      purpose="private_profile_evaluation", build="76")))
        prepare(owner_id=owner, snapshot=root/"snapshot", consent=root/"consent",
                key=root/"key", output=root/"run")
        return list(source_index(root/"run").values())

    def test_track_credits_and_counters_come_from_typed_fields_only(self):
        song = dict(source="apple_music", data_type="library_song", item_id="private",
                    name="River · plays=999", creator="Reeds",
                    extra=dict(composer="A. Yew", album="Low Tide (Original Score)", genres="Folk",
                               isrc="USZZ12412345", catalog_id="123456789", play_count=12,
                               last_played="2025-01-01", subject="inferred", work="invented"))
        like = dict(source="apple_music", data_type="rating", item_id="private", extra=dict(value=1))
        cards = self.music([song, like, dict(song, excluded=True, name="excluded")])
        track, rating = rows(cards)
        self.assertEqual(track[4], dict(title="River · plays=999", artist="Reeds", composer="A. Yew",
                                        album="Low Tide (Original Score)", genre="Folk",
                                        plays=12, last_played="2025-01-01"))
        self.assertEqual(rating[1:4], ["apple_music", "Explicit like", None])
        self.assertEqual(rating[4]["value"], "1")
        self.assertNotIn("plays", rating[4])
        self.assertEqual(rating[5], track[5])
        for token in ("private", "USZZ12412345", "123456789", "inferred", "invented", "excluded"):
            self.assertNotIn(token, str([track, rating]))

    def test_mirrors_preserve_source_specific_details_in_one_row(self):
        song = dict(source="apple_music", data_type="library_song", name="Spring", creator="Spring",
                    extra=dict(album="North", composer="A. Yew"))
        device = dict(song, source="music_library", extra=dict(album="North", plays=9, skips=0, rating=4))
        entry, = rows(self.music([song, device]))
        self.assertEqual(entry[1], "music_library")
        self.assertEqual(entry[4], dict(title="Spring", artist="Spring", album="North",
                                        plays=9, skips=0, stars=4,
                                        same_entry=dict(source="apple_music", composer="A. Yew")))

    def test_lifetime_counts_do_not_create_new_actions_or_erase_a_dislike(self):
        track = dict(source="apple_music", data_type="library_song", name="Autumn", creator="Glade",
                     item_id="private", extra=dict(released="1998"))
        prior, = self.music([track])
        repeated = dict(track, extra=dict(released="1998", play_count=300))
        dislike = dict(source="apple_music", data_type="rating", item_id="private",
                       detail="disliked", extra=dict(value=-1))
        cards = self.music([repeated, repeated, dislike])
        self.assertEqual(cards[0]["stable_id"], prior["stable_id"])
        played, opposed = rows(cards)
        self.assertEqual((played[4]["plays"], played[4]["released"]), (300, "1998"))
        self.assertEqual(opposed[4]["rating"], "disliked")
        self.assertEqual(played[5], opposed[5])

    def test_missing_performer_stays_unknown(self):
        card, = self.music([dict(source="music_library", data_type="library_song",
                                 name="Quiet", extra="composer=Morning;album=Summer;plays=20 times")])
        self.assertEqual(rows([card])[0][4], dict(title="Quiet", composer="Morning", album="Summer"))
