"""No network, credentials, or models. Exercise the batched verification path."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock

from personality_worker import Live
from photo_verification import Snapshot, Verifier
import source_files
from test_source_files import Local, PHOTO, SECOND, View, encoded


class VerificationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.p = Local(Path(temp.name))
        self.p.cache_root.mkdir()
        self.p.links[0]["source"] = "photos"
        self.p.objects.update({source_files.MANIFEST: encoded(self.p.manifest), PHOTO: b"sample"})

    def snapshot(self):
        p = self.p
        return Snapshot(p.owner, p.files(None), p.enrolled, deepcopy(p.links), [], [])

    def fast(self):
        self.p.verifier = MagicMock(connections=1)
        self.p.verifier.read.side_effect = self.snapshot

    def test_delta_drops_missing_files_and_whole_prefixes(self):
        v = Verifier(self.p.owner, None)
        initial = v._merge([("aa", "1", {PHOTO: ["v1", 3], PHOTO + "a": ["v2", 4]}),
                            ("bb", "2", {SECOND: ["v3", 5]})])
        self.assertEqual(v._merge([]), initial)
        self.assertEqual(v.rows, 3)
        now = v._merge([("aa", "3", {PHOTO: ["v4", 3]}), ("bb", None, None)])
        self.assertEqual(now, {PHOTO: ["v4", 3]})
        self.assertEqual(initial[PHOTO], ["v1", 3])
        self.assertEqual(len(initial), 3)
        self.assertEqual(v.rows, 4)

    def test_current_job_and_inventory_share_a_fresh_transaction(self):
        db = MagicMock(closed=False)
        login = MagicMock(return_value=db)
        v = Verifier(self.p.owner, login)
        job = dict(import_id="one", revision="r")
        pending = MagicMock()
        pending.fetchall.side_effect = [[("one", "r")], [("other", "r")]]
        change = MagicMock()
        change.fetchall.return_value = [("aa", "1", {PHOTO: ["v1", 3]})]
        def query(sql, params=()):
            if "personality_jobs" in sql:
                self.assertEqual(params, (self.p.owner,))
                return pending
            if "storage.objects" in sql:
                self.assertEqual(params[0], str(self.p.owner) + "/%")
                return change
        db.execute.side_effect = query
        self.assertEqual(v.read(job=job), {PHOTO: ["v1", 3]})
        with self.assertRaises(source_files.ex.Refused):
            v.read(job=job)
        self.assertEqual(login.call_count, 1)
        self.assertEqual(db.pipeline.call_count, 2)
        self.assertEqual(v.rows, 1)
        db.close.assert_called_once()

    def test_same_inventory_then_timestamp_refresh_then_real_change(self):
        p = self.p
        original = source_files.photo_inventory(p, View)
        self.fast()
        self.assertEqual(source_files.photo_inventory(p, Live), original)
        p.objects[source_files.MANIFEST] = encoded(dict(p.manifest, written_at="2026-01-01T00:00:00Z"))
        self.assertEqual(source_files.photo_inventory(p, Live), original)
        self.assertEqual(p.downloads.count(source_files.MANIFEST), 2)
        p.objects[PHOTO] = b"edited"
        self.assertNotEqual(source_files.photo_inventory(p, Live)[0], original[0])
        self.assertNotIn(PHOTO, p.downloads)

    def test_two_controls_share_one_post_download_check_and_reuse(self):
        self.fast()
        p = self.p
        self.assertEqual(set(source_files.photo_inventory(p, Live)[1]), {PHOTO})
        self.assertEqual(p.verifier.read.call_count, 2)
        self.assertCountEqual(p.downloads, [source_files.ex.IMPORT, source_files.MANIFEST])
        source_files.photo_inventory(p, Live)
        self.assertEqual(p.verifier.read.call_count, 3)
        self.assertEqual(len(p.downloads), 2)

    def test_revoked_during_fetch_does_not_cache_unverified_controls(self):
        self.fast()
        first = self.snapshot()
        self.p.enrolled = False
        self.p.verifier.read.side_effect = [first, self.snapshot()]
        with self.assertRaises(source_files.ex.Refused):
            source_files.photo_inventory(self.p, Live)
        self.assertFalse(any(p.is_file() for p in self.p.cache_root.rglob("*")))

    def test_replaced_control_reloads_before_use(self):
        self.fast()
        first = self.snapshot()
        self.p.objects[source_files.MANIFEST] = encoded(dict(self.p.manifest, written_at="new"))
        self.p.verifier.read.side_effect = [first, self.snapshot(), self.snapshot()]
        self.assertEqual(set(source_files.photo_inventory(self.p, Live)[1]), {PHOTO})
        self.assertEqual(self.p.downloads.count(source_files.MANIFEST), 2)
        self.assertIsNone(source_files._cached_control(self.p, first.files[source_files.MANIFEST], source_files.MANIFEST))
