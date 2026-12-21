"""Synthetic inputs only. The screen operates before model observations."""
from copy import deepcopy
from hashlib import sha256
from unittest import TestCase

from written_ontology.sol_screen import music_mirrors, screen
from written_ontology.sol_standalone import prepare_account


def text(key, **fields):
    card = dict(id=key, source="chatgpt", action="said", context="I test drafts early.",
                date="2025-01", event="V1", stable_id="E" + key)
    return {**card, **fields}


def frame(key, **fields):
    return text(key, source="photos", action="Camera capture", photo=True, context="",
                image_sha256=sha256(b"synthetic jpeg").hexdigest(), ocr_scanned=True) | fields


def details(key, **fields):
    return dict(image=f"images/{key}.jpg", kind="captured",
                metadata={"city": "Imaginary City", "favourite": False}, ocr=[]) | fields


class Screening(TestCase):
    def test_exact_text_duplicates_keep_one_deterministic_representative(self):
        cards = {key: text(key) for key in ("T3", "T1", "T2")}
        original = deepcopy(cards)
        plan = screen(cards)
        self.assertEqual(plan.aliases, {"T2": "T1", "T3": "T1"})
        self.assertEqual(plan.skipped, {})
        self.assertEqual(plan, screen(dict(reversed(cards.items()))))
        self.assertEqual(original, cards)

    def test_no_fuzzy_match_or_frequency_cutoff(self):
        cards = {f"T{i}": text(f"T{i}", event=f"V{i}") for i in range(500)}
        changes = [dict(source="claude"), dict(action="did"), dict(date="2025-01 to 2025-02"),
                   dict(date=None), dict(event=None), dict(context="I test drafts early?"),
                   dict(context="I rarely test drafts early."), dict(context="I test drafts EARLY."),
                   dict(context="茶"), dict(context="🎻"), dict(context="0"), dict(context="?"),
                   dict(source="netflix", action="Watched", context="R"),
                   dict(source="netflix", action="Saved to list", context="R")]
        cards.update({f"U{i}": text(f"U{i}", **change) for i, change in enumerate(changes)})
        self.assertEqual(screen(cards).aliases, {})
        self.assertEqual(screen(cards).skipped, {})

    def test_only_specific_subjectless_text_is_skipped(self):
        anonymous = dict(source="apple_music", action="Rating", date=None, event=None,
                         context="Item unavailable · disliked · value=-1")
        cards = [
            text("a", context="  ", event=None), text("b", **anonymous),
            text("c", source="photos", action="Library summary", context="Photo library · analysed=0", event=None),
            text("d", source="apple_music", action="Account status", context="Music subscription", event=None),
            text("e", source="twitter", action="likes", context="Language=und", event="V2"),
            text("f", **anonymous) | {"context": "Item unavailable · Ceramics · value=-1"},
            text("g", **anonymous) | {"event": "V1"},
            text("h", context=anonymous["context"]),
            text("i", source="photos", action="Library summary", context="Photo library · screenshots=5"),
            text("j", source="twitter", action="likes", context="陶 · Language=und"),
            text("k", source="apple_music", action="Library track", context="Music subscription"),
            text("l", source="apple_calendar", action="Cancelled entry", context="Clay"),
            text("m", source="apple_calendar", action="Scheduled entry", context="Clay"),
        ]
        plan = screen({c["id"]: c for c in cards})
        self.assertEqual(plan.skipped, {"a": "empty-text", "b": "unidentified-rating",
                                        "c": "library-counts", "d": "account-status",
                                        "e": "no-post-content"})
        self.assertEqual(plan.aliases, {})

    def test_other_action_can_identify_a_sparse_record(self):
        cards = {
            "T1": text("T1", source="twitter", action="likes", context="Language=und"),
            "T2": text("T2", source="twitter", action="bookmarks", context="Link title=Glazing clay"),
            "T3": text("T3", source="twitter", action="likes", context="Language=und", event="V2"),
        }
        plan = screen(cards)
        self.assertEqual(plan.skipped, {"T3": "no-post-content"})
        self.assertEqual(plan.aliases, {})

    def test_photo_alias_requires_same_bytes_and_all_context(self):
        ids = [f"P{i:04d}" for i in range(1, 12)]
        cards = {key: frame(key) for key in ids}
        scans = {key: details(key) for key in ids}
        scans["P0002"]["metadata"] = dict(reversed(scans["P0002"]["metadata"].items()))
        cards["P0003"]["image_sha256"] = sha256(b"another view").hexdigest()
        cards["P0004"]["action"] = "Screenshot"
        cards["P0005"]["date"] = "2025-02"
        cards["P0006"]["event"] = "V2"
        scans["P0007"]["metadata"]["favourite"] = True
        scans["P0008"]["ocr"] = ["Clay"]
        scans["P0009"]["kind"] = "saved"
        scans["P0010"]["ocr"] = None
        cards["P0010"]["ocr_scanned"] = False
        scans["P0011"]["metadata"]["created"] = "2025-01-01T18:30:00Z"
        original = deepcopy((cards, scans))
        plan = screen(cards, scans)
        self.assertEqual(plan.aliases, {"P0002": "P0001"})
        self.assertEqual(plan.skipped, {})
        self.assertEqual(original, (cards, scans))

    def test_duplicate_across_width_boundary_keeps_earliest_and_distinct_originals(self):
        cards = {key: frame(key) for key in ("P10000", "P9999", "P10001", "P10002", "P10003")}
        scans = {key: details(key) for key in cards}
        # Different source bytes can produce the same normalized review image.
        cards["P10001"]["upload_sha256"] = sha256(b"different original").hexdigest()
        scans["P10002"]["metadata"]["favourite"] = True
        cards["P10003"]["action"] = "Screenshot"
        plan = screen(cards, scans)
        self.assertEqual(plan.aliases, {"P10000": "P9999"})
        self.assertEqual(plan.skipped, {})

    def test_incomplete_photo_context_retains_every_frame(self):
        cards = {key: frame(key) for key in ("P0001", "P0002")}
        self.assertEqual(screen(cards).aliases, {})
        scans = {key: details(key) for key in cards}
        for field in ("image", "kind", "metadata", "ocr"):
            with self.subTest(missing=field):
                partial = deepcopy(scans)
                del partial["P0002"][field]
                self.assertEqual(screen(cards, partial).aliases, {})
        for card in cards.values():
            del card["image_sha256"]
        self.assertEqual(screen(cards, scans).aliases, {})


class MusicMirrors(TestCase):
    def setUp(self):
        track = dict(data_type="library_song", name="Clay", creator="Studio")
        release = dict(album="Wheel", released="2022-02-02")
        device = dict(track, item_id="1", source="music_library", detail="",
                      extra=dict(release, plays="7", genre="Pop", last_played="2025-01-02", added="2023-03-03"))
        cloud = dict(track, item_id="2", source="apple_music", detail="Wheel",
                     extra=dict(release, genres="Pop|Acoustic", resource_type="library-songs"))
        rows, _, _ = prepare_account(dict(connections=["music_library", "apple_music"],
                                          records=[device, cloud]), b"synthetic-test-key", internal=True)
        self.cards = {card["id"]: card for card in rows}
        self.device, self.cloud = rows
        self.pair = {self.cloud["id"]: self.device["id"]}

    def test_projected_track_retains_complementary_fields_and_missing_date(self):
        original = deepcopy(self.cards)
        self.assertIsNone(self.cloud["date"])
        self.assertIn("Wheel · album=Wheel", self.cloud["context"])
        self.assertEqual(music_mirrors(self.cards, set()), self.pair)
        self.assertEqual(music_mirrors(dict(reversed(self.cards.items())), set()), self.pair)
        self.assertEqual(self.cards, original)
        self.assertEqual(screen(self.cards).aliases, {})

    def test_mirrors_allow_missing_recording_ids_but_never_conflicting_ones(self):
        self.cloud.update(isrc="USZZ12412345", catalog_id="123456789")
        self.assertEqual(music_mirrors(self.cards, set()), self.pair)
        for key, value in (("isrc","USZZ12412346"), ("catalog_id","123456780")):
            self.device[key] = value
            self.assertFalse(music_mirrors(self.cards, set()))
            self.device[key] = self.cloud[key]
            self.assertEqual(music_mirrors(self.cards, set()), self.pair)

    def test_same_day_at_different_precision_but_no_conflicting_dates(self):
        self.cloud["date"] = self.device["date"]
        self.cloud["context"] += " · date_added=2023-03-03T12:30:00Z · last_played=2025-01-02T15:00:00Z"
        self.assertEqual(music_mirrors(self.cards, set()), self.pair)
        initial = self.cloud["context"]
        for old, new in [("2023-03-03", "2023-03-02"), ("2025-01-02", "2025-01-03"),
                         ("2025-01-02T15:00:00Z", "unknown")]:
            self.cloud["context"] = initial.replace(old, new)
            self.assertEqual(music_mirrors(self.cards, set()), {})
        self.cloud["context"] = initial
        self.device["context"] = self.device["context"].replace("2025-01-02", "2025-01-02T14:00:00Z")
        self.assertEqual(music_mirrors(self.cards, set()), {})
        self.cloud["context"] = "Clay · Studio · album=Wheel · date_added=2023-03-03"
        self.assertEqual(music_mirrors(self.cards, set()), {})

    def test_require_exact_title_artist_album_and_compatible_fields(self):
        for context in ("Clay · Studio", "Clay · album=Wheel", "Clay · Studio · album=",
                        "Clays · Studio · album=Wheel", "Clay · Studios · album=Wheel",
                        "Clay · Studio · album=Wheel deluxe", "Clay · Studio · Live · album=Wheel",
                        "Clay · Studio · album=Wheel · album=Other", "Clay · Studio · album=Wheel · remix",
                        "Clay · Studio · album=Wheel · released=2023-02-02",
                        "Clay · Studio · album=Wheel · plays=9"):
            with self.subTest(context=context):
                self.cloud["context"] = context
                self.assertEqual(music_mirrors(self.cards, set()), {})

    def test_only_one_unambiguous_eligible_pair_in_the_same_nonempty_event(self):
        for changes in (dict(source="music_library"), dict(source="another"), dict(event=None),
                        dict(event=""), dict(event="other"), dict(date="2025-01-03"),
                        dict(action="Explicit like"), dict(action="Recently played")):
            cards = {**self.cards, self.cloud["id"]: self.cloud | changes}
            self.assertEqual(music_mirrors(cards, set()), {})
        for key in self.cards:
            self.assertEqual(music_mirrors(self.cards, {key}), {})
        for card in self.cards.values():
            other = dict(card, id="other", context="Clay · Studio · album=Other edition")
            cards = {**self.cards, "other": other}
            self.assertEqual(music_mirrors(cards, set()), {})
            self.assertEqual(music_mirrors(cards, {"other"}), self.pair)

    def test_event_may_also_have_distinct_plays_and_likes(self):
        for key, action in [("play1", "Recently played"), ("play2", "Recently played"),
                            ("like", "Explicit like"), ("item", "Playlist item")]:
            self.cards[key] = dict(self.cloud, id=key, action=action)
        self.assertEqual(music_mirrors(self.cards, set()), self.pair)
