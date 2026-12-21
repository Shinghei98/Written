"""Invented personal archives only. No connection credentials or external services."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from written_ontology.sol_personal import read_personal


_KEY = b"example-only-key"
_WATCH = dict(header="YouTube", products=["YouTube"], title="Watched Relief printing",
              titleUrl="https://www.youtube.com/watch?v=Abc123_-xyz", time="2026-01-02T10:04:34Z")
_POST = dict(id_str="120340569876", created_at="Wed May 21 12:34:45 +0000 2025",
             full_text="I carved a block print", retweeted=False)


class PersonalArchiveTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, name, contents):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents if isinstance(contents, str) else json.dumps(contents), encoding="utf-8")

    def test_actions_minimized_and_same_day_is_one_episode(self):
        prefix = "Takeout/YouTube and YouTube Music/"
        self.write(prefix + "history/watch-history.json", [
            _WATCH, dict(_WATCH, time="2026-01-02T10:15:00Z"), dict(_WATCH, time="2026-01-03T10:00:00Z"),
        ])
        self.write(prefix + "history/search-history.json", [
            dict(_WATCH, title="搜尋了「版畫」", titleUrl="https://www.youtube.com/results?search_query=%E7%89%88%E7%95%AB"),
        ])
        channel = "UC" + "z" * 22
        self.write(prefix + "subscriptions/subscriptions.csv",
                   "\ufeffChannel Id,Channel Url,Channel Title\n"
                   f"{channel},https://www.youtube.com/channel/{channel},Studio press\n")
        self.write(prefix + "playlists/Liked videos-videos.csv",
                   "Video ID,Playlist Video Creation Timestamp\n"
                   "Abc123_-xyz,2026-01-02 10:08:00 UTC\nUnknown1234,2026-01-02 10:12:00 UTC\n")
        result = cards, groups, coverage = read_personal(self.root, _KEY)
        self.assertEqual(result, read_personal(self.root, _KEY))
        self.assertCountEqual([c["action"] for c in cards],
                              ["Watched", "Watched", "Searched", "Subscribed", "Liked video"])
        self.assertEqual({c["context"] for c in cards}, {"版畫", "Relief printing", "Studio press"})
        self.assertEqual({c["date"] for c in cards}, {"2026-01", None})
        self.assertEqual(len({c["event"] for c in cards if c["event"]}), 2)
        self.assertCountEqual([i for g in groups for i in g], [c["id"] for c in cards])
        self.assertEqual(sorted(map(len, groups)), [1, 1, 3])
        self.assertIn("UTC day", coverage["personal_youtube"])
        self.assertIn("Unknown", coverage["personal_x"])
        for value in ("https", "Abc123", "2026-01-02", channel):
            self.assertNotIn(value, str(result))
        self.assertNotEqual(cards[0]["id"], read_personal(self.root, b"x" * 16)[0][0]["id"])

    def test_uploader_only_from_a_single_permitted_channel_subtitle(self):
        channel = dict(name="Workshop films", url="https://www.youtube.com/channel/UC" + "z" * 22)
        for subtitles, expected in [
            ([channel], "Relief printing · Channel=Workshop films"),
            ([dict(channel, url="https://example.test/channel/fake")], "Relief printing"),
            ([dict(channel, name="artist@example.org")], "Relief printing"),
            ([dict(channel, excluded=True)], "Relief printing"),
            ([channel, channel], "Relief printing"),
        ]:
            with self.subTest(subtitles=subtitles):
                self.write("watch-history.json", [dict(_WATCH, subtitles=subtitles)])
                cards, _, _ = read_personal(self.root, _KEY)
                self.assertEqual(cards[0]["context"], expected)
                self.assertNotIn("https", str(cards))

    def test_only_owner_post_text(self):
        own = dict(_POST, full_text="@Other I carved a block print https://t.co/link "
                                    "test@example.org +1 (222) 333-4444", entities={"urls": ["private"]})
        invalid = [dict(_POST, **changes, id_str=str(i)) for i, changes in enumerate([
            {"retweeted": True}, {"full_text": "RT @Other: personal text"}, {"quoted_status_id": "1"},
            {"full_text": "Comment RT @Other: copied words"}, {"full_text": "\u200bRT @Other: copied"},
            {"full_text": "access_token=short"}, {"full_text": "Secret: do not use"},
            {"retweeted_status": {"full_text": "Other"}}, {"excluded": True}, {"synthetic": True},
            {"full_text": "Password: no"}, {"full_text": "My medical records"}, {"full_text": "@Other"},
        ])]
        self.write("data/tweets.js", "window.YTD.tweets.part0 = " +
                   json.dumps([{"tweet": t} for t in [own, own] + invalid]) + ";")
        cards, groups, coverage = read_personal(self.root, _KEY)
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["context"], _POST["full_text"])
        self.assertEqual(card["date"], "2025-05")
        self.assertEqual(card["action"], "Authored post")
        self.assertEqual(card["source"], "personal_x")
        self.assertEqual(groups, [[card["id"]]])
        self.assertNotIn(_POST["id_str"], str((cards, groups, coverage)))

    def test_exclude_snapshots_wrong_actions_unknown_language_and_private_fields(self):
        self.write("watch-history.json", [
            dict(_WATCH, source="youtube"), dict(_WATCH, extra={"synthetic": True}),
            dict(_WATCH, synthetic=True), dict(_WATCH, excluded=True), dict(_WATCH, time="undated"),
            dict(_WATCH, title="Watched https://example.org"), dict(_WATCH, title="Watched token=abc"),
            dict(_WATCH, title="Searched for music"), dict(_WATCH, title="Something"),
            dict(_WATCH, titleUrl="https://invalid.test/watch?v=Abc123_-xyz"),
            {"source": "health", "name": "do not use"},
        ])
        self.write("search-history.json", {"records": [_WATCH], "connections": ["youtube"]})
        self.write("tweets.js", [{"tweet": _POST}])
        self.write("subscriptions.csv", "source,action,context\nyoutube,Subscribed,Another channel\n")
        self.write("api/other/watch-history.json", [_WATCH])
        self.write("data/like.js", "window.YTD.like.part0 = []")
        self.assertEqual(read_personal(self.root, _KEY)[:2], ([], []))
        with self.assertRaises(ValueError):
            read_personal(self.root, b"short")

    def test_no_javascript_or_symlinks(self):
        self.write("unexpected.json", [_WATCH])
        (self.root / "watch-history.json").symlink_to(self.root / "unexpected.json")
        self.assertEqual(read_personal(self.root, _KEY)[0], [])
        self.write("tweets.js", "window.YTD.tweets.part0 = []; alert('secret')")
        with self.assertRaisesRegex(ValueError, "^Invalid archive data in tweets.js$"):
            read_personal(self.root, _KEY)
