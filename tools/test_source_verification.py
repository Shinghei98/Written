"""Synthetic, offline verification of the experiment and final job paths."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

import personality_worker as worker
import source_verification as sv
import export_internal_recall as ex


class Verification(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen",side_effect=AssertionError("offline only")))
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.owner = uuid4()
        self.project = MagicMock(owner=self.owner,version="grant")
        self.db = MagicMock()
        self.job = dict(import_id=str(uuid4()),revision="r")
        self.version = ("r",{"steam":"first","chatgpt":"report"},"controls",None)
        self.stamps = 0
        self.names = ["steam","chatgpt"]
        self.links = [dict(user_id=str(self.owner),source=s,connected_at="2025-01-01T00:00:00Z")
                      for s in self.names]
        self.records = dict(steam=[],chatgpt=[dict(user_id=str(self.owner),source="chatgpt",
                            data_type="personality_v4",item_id="current",detail="Private report",
                            extra=dict(import_id=self.job["import_id"]))])
        self.marker = dict(owner_id=str(self.owner),build="81",purpose="private_profile_evaluation",
                           schema=ex.IMPORT_SCHEMA)
        self.objects = self.folder/"objects"
        self.objects.mkdir()
        ex._save(self.objects/ex.IMPORT,self.marker)
        self.files = {ex.IMPORT:["v1",(self.objects/ex.IMPORT).stat().st_size]}
        self.db.execute.side_effect = self.query
        self.connect = MagicMock(return_value=self.db)
        self.export = self.folder/"export"

    def query(self,sql,params=()):
        cursor = MagicMock()
        if sql == sv.STAMP:
            self.assertEqual(params["owner"],self.owner)
            self.stamps += 1
            rows = [] if self.version is None else [self.version]
        elif sql == ex.Supabase.RECORDS:
            self.assertEqual(params[0],self.owner)
            rows = [(row,) for row in self.records[params[1]]]
        elif sql == ex.LINKS_SQL:
            rows = [(row,) for row in self.links]
        elif "select private.profile_test_eligible" in sql:
            rows = [(True,)]
        elif sql == ex.PRESET_SQL or "to_jsonb(d) - 'detail'" in sql or sql.startswith("set "):
            rows = []
        else:
            self.fail("Unexpected SQL")
        cursor.fetchall.return_value = rows
        cursor.__iter__.return_value = rows
        return cursor

    def bind(self, sample=False):
        options = dict(since=datetime.now(timezone.utc)) if sample else dict(job=self.job)
        guard = sv.SourceGuard(self.project,self.connect,**options)
        self.addCleanup(guard.close)
        view = worker.VerifiedLive(self.project,self.db,self.files,self.objects)
        self.assertEqual(view.ready(),set(self.names))
        guard.bind(self.db,view,self.export,create=not self.export.exists())
        self.assertFalse(hasattr(view,"_batch_rows"))
        return guard

    def test_export_recheck_and_pending_job_have_same_full_comparison(self):
        job = self.bind()
        sample = self.bind(sample=True)
        self.assertEqual(job.expected,sample.expected)
        self.assertEqual(job.params["job"],self.job["import_id"])
        self.assertIsNone(sample.params["job"])
        self.assertEqual(json.loads((self.export/"snapshot.json").read_bytes())["records"],
                         self.records["chatgpt"])
        self.records["steam"].append(dict(user_id=str(self.owner),source="steam",
                                      data_type=sorted(ex.record_types("steam"))[0],
                                      item_id="new",extra={}))
        with self.assertRaisesRegex(ex.Refused,"records changed"):
            self.bind(sample=True)

    def test_cutoff_reuses_only_requested_input_and_does_not_wait_for_photo_summaries(self):
        self.names.append("photos")
        self.links.append(dict(user_id=str(self.owner),source="photos",record_count=500,
                               connected_at="2025-01-01T00:00:00Z"))
        manifest = dict(visibility="visible-only-v1", selection=worker.PILOT_PHOTO_POLICY,
                        photos_still_to_upload=0, count=0, photos=[])
        self.files = worker.CutoffFiles(self.files, manifest, {})
        ex._save(self.objects/"manifest.json", self.files.manifest)
        guard = self.bind()
        self.assertNotIn("photos", guard.params["names"])
        self.links[-1].update(record_count=27, last_distilled_at="2025-03-01T00:00:00Z")
        self.assertEqual(self.bind().expected, guard.expected)
        self.version = ("superseded",*self.version[1:])
        with self.assertRaises(sv.Changed):
            guard(publication=self.db)

    def test_shared_window_reuses_one_socket_and_final_check_is_forced(self):
        with patch.object(sv,"monotonic",return_value=20):
            guard = self.bind()
            guard()
            guard.local()
            self.assertEqual(self.stamps,1)
        with patch.object(sv,"monotonic",return_value=31),ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda _:guard(),range(12)))
            self.assertEqual(self.stamps,2)
            guard(force=True)
            self.connect.assert_called_once()
            self.assertEqual(self.stamps,3)
            locked = MagicMock()
            locked.execute.side_effect = self.query
            guard(publication=locked)
            locked.execute.assert_called_once()
            self.assertEqual(self.stamps,4)
            with self.assertRaises(sv.Changed):
                guard()

    def test_changed_record_or_withdrawal_blocks_dispatch_and_release(self):
        original = self.version
        for replacement in [None,("changed",*original[1:]),
                            ("r",{"steam":"edited"},"controls",None),
                            ("r",original[1],"changed",None),("r",*original[1:3],False)]:
            guard = self.bind()
            self.version = replacement
            with self.assertRaises(sv.Changed):
                guard(force=True)
            self.version = original
            with self.assertRaises(sv.Changed):
                guard(publication=self.db)

    def test_deadlines_apply_without_a_write_even_during_a_shared_window(self):
        until = datetime.now(timezone.utc)+timedelta(minutes=5)
        self.records["chatgpt"][0]["extra"]["expires_at"] = until.isoformat()
        guard = self.bind()
        self.assertEqual(guard.expires,until)
        snap = json.loads((self.export/"snapshot.json").read_bytes())
        earlier = until-timedelta(minutes=2)
        snap["records"].append(dict(source="youtube", collected_at=(earlier-timedelta(days=30)).isoformat()))
        (self.export/"snapshot.json").write_text(json.dumps(snap))
        self.assertEqual(sv._expiry(self.export),earlier)
        with patch.object(sv,"datetime") as dt:
            dt.now.return_value = until
            with self.assertRaises(sv.Changed):
                guard()
            self.assertEqual(self.stamps,1)

    def test_network_failure_does_not_extend_trust(self):
        guard = self.bind()
        self.connect.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            guard(force=True)
        with self.assertRaises(sv.Changed):
            guard()

    def test_changed_state_in_locked_transaction_aborts_publication(self):
        guard = self.bind()
        guard.files = self.files
        def seal(**kwargs):
            target = kwargs["output"]
            target.mkdir()
            raw = b"receipt"
            (target/"predictions.json").write_bytes(raw)
            return self.owner,dict(chatgpt_import_id=self.job["import_id"], review_mode=worker.DIRECT),worker.sha256(raw).hexdigest()
        self.version = None
        with patch.object(worker,"verified_receipt",side_effect=seal), \
                patch.object(worker,"focused_deck",return_value=([],[])), \
                patch.object(worker,"_stable_inputs") as inputs,patch.object(worker,"_publish") as publish:
            inputs.return_value.__enter__.return_value = (self.db,self.files)
            with self.assertRaises(sv.Changed):
                worker.finish(self.project,self.folder,self.job,verification=guard)
            publish.assert_not_called()
            self.assertTrue(inputs.call_args.kwargs["write"])
