"""No network, credentials, or models. Exercise the batched verification path."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock

from personality_worker import Live
from photo_verification import CutoffFiles, Snapshot, Verifier, bind_files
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
        v = Verifier(self.p.owner, None, MagicMock())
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
        storage = MagicMock()
        v = Verifier(self.p.owner, login, storage)
        job = dict(import_id="one", revision="r")
        pending = MagicMock()
        pending.fetchall.side_effect = [[("one", "r")], [("other", "r")]]
        change = MagicMock()
        change.fetchall.return_value = [("aa", "1", {PHOTO: ["v1", 3]})]
        def query(sql, params=()):
            if "private.import_storage_root" in sql:
                self.assertEqual(params, (self.p.owner,))
                result = MagicMock()
                result.fetchone.return_value = (str(self.p.owner), None, None, False)
                return result
            if "personality_jobs" in sql:
                self.assertEqual(params, (self.p.owner,))
                return pending
            if "private.current_import_objects" in sql:
                self.assertEqual(params[0], str(self.p.owner) + "/%")
                return change
        db.execute.side_effect = query
        self.assertEqual(v.read(job=job), {PHOTO: ["v1", 3]})
        storage.bind.assert_called_once_with(str(self.p.owner))
        with self.assertRaises(source_files.ex.Refused):
            v.read(job=job)
        self.assertEqual(login.call_count, 1)
        self.assertEqual(db.pipeline.call_count, 2)
        self.assertEqual(v.rows, 1)
        db.close.assert_called_once()

    def test_job_without_photos_does_not_bind_leftover_files_or_late_uploads(self):
        files = self.p.files(None)
        active = (str(self.p.owner), None, None, True)
        controls = bind_files(MagicMock(), active, files)
        self.assertEqual(set(controls),{source_files.ex.IMPORT})
        files[SECOND] = ["later", 50]
        self.assertEqual(bind_files(MagicMock(), active, files), controls)
        self.assertEqual(bind_files(MagicMock(), (*active[:3], False), files), files)

    def test_cutoff_checks_exact_versions_and_visibility(self):
        files = {PHOTO:["v1", 3], SECOND:["v2", 3], source_files.MANIFEST:["late", 8]}
        doc = self.p.manifest
        result = CutoffFiles(files, doc, {PHOTO:"v1"})
        self.assertEqual(set(result), {PHOTO,source_files.MANIFEST})
        self.assertNotEqual(result[source_files.MANIFEST], ["late",8])
        for versions in ({}, {PHOTO:"v2"}, {SECOND:"v2"}, {PHOTO:"v1",SECOND:"v2"}):
            with self.subTest(versions=versions), self.assertRaises(source_files.ex.Refused):
                CutoffFiles(files, doc, versions)
        hidden = dict(doc, photos=[dict(doc["photos"][0], metadata={"hidden":True})])
        with self.assertRaises(source_files.ex.Refused):
            CutoffFiles(files, hidden, {PHOTO:"v1"})

    def test_download_verifier_uses_the_same_cutoff_after_late_uploads(self):
        db = MagicMock(closed=False)
        verifier = Verifier(self.p.owner, lambda:db, MagicMock())
        self.addCleanup(verifier.close)
        scope, pending, delta = MagicMock(), MagicMock(), MagicMock()
        scope.fetchone.return_value = (str(self.p.owner), self.p.manifest, {PHOTO:"v1"}, False)
        pending.fetchall.return_value = [("one","r")]
        delta.fetchall.side_effect = [[("aa","1",{PHOTO:["v1",3]})],
                                     [("bb","2",{SECOND:["v3",4]}),("-","3",{"manifest.json":["v2",5]})]]
        def query(sql, params=()):
            if "private.personality_photo_cutoffs" in sql: return scope
            if "personality_jobs" in sql: return pending
            if "private.current_import_objects" in sql: return delta
        db.execute.side_effect = query
        job = dict(import_id="one",revision="r")
        before = verifier.read(job=job)
        self.assertEqual(set(before), {"manifest.json", PHOTO})
        self.assertEqual(before, verifier.read(job=job))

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
