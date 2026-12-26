"""Synthetic worker lifecycle checks. Never opens a database or a model session."""
from contextlib import contextmanager, redirect_stdout
from hashlib import sha256
import hmac
from io import BytesIO, StringIO
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import personality_worker as worker
from test_export_internal_recall import AT, Fake, PHOTO, encoded
from written_ontology.question_concepts import concept_key
from written_ontology.sol_pipeline import _json


MANIFEST = worker.source_files.MANIFEST


class WorkerTests(unittest.TestCase):
    def test_invalid_envelope_is_never_replayed_across_retries(self):
        import direct_claims
        import run_sol_analysis as sol
        session = self.project.session()
        card = dict(id="T001", stable_id="game", source="steam", context="Record",
                    action="saved", date=None, event=None)
        job = direct_claims.investigation([card])
        def response(n):
            return dict(findings=[dict(target="game", name="New evidence", original="", parent="",
                                       evidence=[dict(role="targeted", ids=[n])], reason="In library.")])
        with patch.object(sol, "_codex", return_value={"findings": None}) as model:
            for reader in (session, self.project.session()):
                with self.assertRaises(sol.RequestExhausted):
                    reader.read(job,self.folder,None)
            self.assertEqual(model.call_count,1)
            model.return_value = response(1)
            revised = dict(card, context="New evidence")
            new = direct_claims.investigation([revised])
            self.assertEqual(len(session.read(new,self.folder,None)["claims"]),1)
            self.assertEqual(model.call_count,2)

    def test_paused_import_waits_for_changed_job(self):
        self.project.exhausted.add("request")
        self.project.paused_job = self.job
        self.project.pending.side_effect = [self.job, dict(self.job,revision="b"*64)]
        with patch.object(worker, "prepare_job", side_effect=worker.NotReady("changed")) as prepare:
            worker.drain(self.project)
            prepare.assert_not_called()
            with self.assertRaisesRegex(worker.NotReady, "changed"):
                worker.drain(self.project)
            prepare.assert_called_once()
        self.assertFalse(self.project.exhausted)
        self.assertIsNone(self.project.paused_job)

    def test_version_mismatch_blocks_dispatch(self):
        self.db.execute.return_value.fetchone.return_value = ("legacy",)
        with patch.object(worker, "prepare_job") as prepare, self.assertRaises(worker.NotReady):
            worker.drain(self.project)
        prepare.assert_not_called()

    def test_equal_source_counts_cannot_substitute_for_matching_sources(self):
        (self.folder/"run").mkdir()
        (self.folder/"run"/"evidence.json").write_text(json.dumps([dict(action="said", context="Walked outdoors.")]))
        proof = dict(chatgpt_import_id=self.job["import_id"], sources=["claude", "steam"],
                     personality_provider="claude", cards_by_source={"claude": 1, "steam": 1})
        with (patch.object(worker, "current", return_value=({"chatgpt","amazon"}, {})) as snapshot,
              patch.object(worker, "verified_proof", return_value=proof)):
            with self.assertRaises(worker.NotReady):
                worker.prepare_job(self.project, self.folder, self.job)
            snapshot.return_value = ({"chatgpt","steam"}, {})
            self.assertEqual(worker.prepare_job(self.project, self.folder, self.job), self.folder/"run")

    def test_pending_job_with_cached_prompt_stops_before_reader_or_publication(self):
        run = self.folder/"run"
        (run/"screen").mkdir(parents=True)
        (run/"screen"/"verified.json").write_text("{}")
        invalid = dict(source="chatgpt", action="Unverified AI interpretation",
                       context="Extract evidence about me for a private personal profile.")
        (run/"evidence.json").write_text(json.dumps([dict(action="saved", context="A movie"), invalid]))
        with (patch.object(worker, "current", return_value=(["chatgpt", "photos"], None)),
              patch("run_sol_analysis.analyze") as analyze, patch.object(worker, "finish") as finish,
              self.assertRaisesRegex(worker.NotReady, "paste the assistant")):
            worker.drain(self.project)
        self.assertEqual(self.project.paused_job, self.job)
        analyze.assert_not_called()
        finish.assert_not_called()

    def test_verified_filename_alone_does_not_resume_a_legacy_job(self):
        run = self.folder/"run"
        (run/"screen").mkdir(parents=True)
        (run/"proof.json").write_text("{}")
        (run/"screen"/"verified.json").write_text("{}")
        with (patch.object(worker, "prepare_job", return_value=run), patch.object(worker, "finish") as finish,
              patch("run_sol_analysis.analyze") as analyze, self.assertRaises(worker.Rebuild)):
            worker.drain(self.project)
        finish.assert_not_called()
        analyze.assert_not_called()

    def test_legacy_report_cannot_generate_a_deck(self):
        sealed = self.folder/"sealed"
        sealed.mkdir()
        raw = b'{"claims": []}'
        (sealed/"predictions.json").write_bytes(raw)
        with patch.object(worker.card_delivery, "sealed") as select, self.assertRaises(worker.NotReady):
            worker.focused_deck(self.folder, sha256(raw).hexdigest(), lambda: None)
        select.assert_not_called()

    def test_legacy_import_without_a_cutoff_still_needs_its_full_inventory(self):
        self.photo_import()
        with patch.object(self.project, "session") as session, patch.object(worker,"finish") as finish:
            self.rewrite(encoded(dict(json.loads(self.original), photos_still_to_upload=1)))
            with self.assertRaises(worker.NotReady):
                worker.drain(self.project)
            self.rewrite(self.original)
            del self.data[PHOTO]
            with self.assertRaises(worker.NotReady):
                worker.drain(self.project)
            del self.data[MANIFEST]
            with self.assertRaises(worker.NotReady):
                worker.drain(self.project)
        session.assert_not_called()
        finish.assert_not_called()
        self.assertFalse((self.folder/"anchor.json").exists())

    def test_cutoff_does_not_read_or_wait_for_the_live_manifest_and_stays_frozen_on_retry(self):
        self.photo_import()
        frozen = json.loads(self.original)
        del self.data[MANIFEST]
        available = self.project.files.side_effect
        self.project.files.side_effect = lambda db: worker.CutoffFiles(
            available(db), frozen, {PHOTO:"unchanged"})
        self.project.download = MagicMock(side_effect=self.project.download)
        links = [dict(user_id=str(self.owner), source=s, connected_at=AT) for s in ("photos","chatgpt")]
        with patch.object(worker.Live, "connections", return_value=links):
            worker.current(self.project, self.folder, self.job, export=True)
            receipt = json.loads((self.folder/"export"/"photo-receipt.json").read_bytes())
            self.assertEqual(receipt["files"], {PHOTO: sha256(self.data[PHOTO]).hexdigest()})
            self.assertEqual(receipt["missing"], [])
            self.data["b"*32+".jpg"] = b"late photo"
            self.rewrite(b"stale, unreadable live manifest")
            links[0].update(record_count=500, last_distilled_at="2025-02-04T00:00:00Z")
            _, files = worker.current(self.project, self.folder, self.job)
            self.assertEqual(set(files), {worker.ex.IMPORT,MANIFEST,PHOTO})
            self.assertCountEqual([c.args[1] for c in self.project.download.call_args_list],
                                  [worker.ex.IMPORT, PHOTO])
            with worker._stable_inputs(self.project, self.job, self.folder/"objects", files, write=True):
                pass
        self.assertTrue(self.committed)

    def test_empty_cutoff_excludes_late_and_preexisting_photos_from_prepared_evidence(self):
        self.photo_import()
        frozen = dict(json.loads(self.original),count=0,photos=[])
        available = self.project.files.side_effect
        self.project.files.side_effect = lambda db: worker.CutoffFiles(available(db), frozen, {})
        self.project.download = MagicMock(side_effect=self.project.download)
        report = dict(user_id=str(self.owner), source="chatgpt", item_id="current", data_type="personality_v4",
                      detail=json.dumps(["e01",None,None,None,"did","Made a ceramic bowl."]),
                      extra=dict(import_id=self.job["import_id"]))
        def rows(owner, source, kinds):
            self.assertEqual(source, "chatgpt")
            return [report]
        with patch.object(worker.Live, "records", side_effect=rows):
            run = worker.prepare_job(self.project, self.folder, self.job)
            self.data["b"*32+".jpg"] = b"after cutoff"
            worker.current(self.project, self.folder, self.job)
        proof = json.loads((run/"proof.json").read_bytes())
        self.assertEqual(proof["cards_by_source"], {"photos":0, "chatgpt":1})
        self.assertEqual([c.args[1] for c in self.project.download.call_args_list], [worker.ex.IMPORT])
        self.assertEqual(json.loads((self.folder/"export"/"photo-receipt.json").read_bytes())["files"], {})

    def test_large_database_cutoff_survives_export_preparation_and_late_arrivals(self):
        self.photo_import()
        # Each JPEG is small. The aggregate metadata exceeds the per-object
        # Storage ceiling, but only exists as a frozen database snapshot.
        jpeg = self.data.pop(PHOTO)
        del self.data[MANIFEST]
        photos = [dict(file=f"{i:032x}.jpg",kind="saved",event=str(i),note="x"*1030)
                  for i in range(5000)]
        names = {p["file"] for p in photos}
        self.data.update(dict.fromkeys(names,jpeg))
        frozen = dict(json.loads(self.original), selection="visible-library-v1", count=len(photos),photos=photos)
        versions = dict.fromkeys(names,"unchanged")
        available = self.project.files.side_effect
        self.project.files.side_effect = lambda db: worker.CutoffFiles(available(db),frozen,versions)
        report = dict(user_id=str(self.owner), source="chatgpt", item_id="current", data_type="personality_v4",
                      detail=json.dumps(["e01",None,None,None,"did","Tried making a ceramic bowl."]),
                      extra=dict(import_id=self.job["import_id"]))
        with (patch.object(worker.Live,"image_names",return_value=names),
              patch.object(worker.Live,"records",return_value=[report]),
              patch("incremental_ocr._namespace", return_value=None),
              patch("prepare_internal_recall._scan_images", return_value={})):
            run = worker.prepare_job(self.project, self.folder, self.job)
            self.data[PHOTO] = b"late arrival"
            self.data[MANIFEST] = b"unrelated live inventory"
            _, refreshed = worker.current(self.project, self.folder, self.job)
        self.assertGreater(len(refreshed.manifest), worker.source_files.OBJECT_LIMIT)
        self.assertNotIn(PHOTO,refreshed)
        receipt = json.loads((self.folder/"export"/"photo-receipt.json").read_bytes())
        self.assertEqual(set(receipt["files"]), names)
        self.assertEqual(receipt["missing"], [])
        proof = worker.verified_proof(run, self.owner, self.project.key)
        self.assertEqual(proof["cards_by_source"]["photos"],len(photos))

    def test_full_library_paged_manifest_accepts_more_than_one_page(self):
        self.photo_import()
        self.project.verifier = None
        jpeg = self.data.pop(PHOTO)
        photos = [dict(file=f"{i:032x}.jpg",kind="saved") for i in range(501)]
        names = {p["file"] for p in photos}
        self.data.update(dict.fromkeys(names,jpeg))
        pages = []
        for group in (photos[:500], photos[500:]):
            page = encoded(group)
            name = "manifest-" + sha256(page).hexdigest() + ".json"
            pages.append(dict(file=name,count=len(group)))
            self.data[name] = page
        root = json.loads(self.original)
        del root["photos"]
        self.rewrite(encoded(dict(root, schema="written-photo-manifest-v2", count=len(photos),pages=pages)))
        with patch.object(worker.Live,"image_names",return_value=names):
            worker.current(self.project, self.folder, self.job, export=True)
        saved = json.loads((self.folder/"export"/"photos"/MANIFEST).read_bytes())
        self.assertEqual(saved["photos"], photos)

    def test_pilot_holds_previous_full_inventory_and_only_reads_current_subset(self):
        self.photo_import()
        legacy = json.loads(self.original)
        del legacy["selection"]
        for count, pending in ((5432, 4042), (5432, 0), (1, 0)):
            with self.subTest(count=count, pending=pending):
                self.rewrite(encoded(dict(legacy, count=count, photos_still_to_upload=pending)))
                with self.assertRaisesRegex(worker.NotReady, "current pilot photo inventory"):
                    worker.current(self.project, self.folder, self.job, export=True)
        marked = dict(legacy, selection=worker.LEGACY_PHOTO_POLICY)
        with self.subTest("legacy sample over 500"):
            self.rewrite(encoded(dict(marked, count=501, photos=[dict(file=f"{i:032x}.jpg", kind="saved")
                                                                  for i in range(501)])))
            with self.assertRaisesRegex(worker.NotReady, "current pilot photo inventory"):
                worker.current(self.project, self.folder, self.job, export=True)
        with self.subTest("released sample remains readable despite unrelated extra images"):
            self.data["b"*32+".jpg"] = b"unrelated previously uploaded asset"
            self.rewrite(encoded(marked))
            worker.current(self.project, self.folder, self.job, export=True)
            receipt = json.loads((self.folder/"export"/"photo-receipt.json").read_bytes())
            self.assertEqual(set(receipt["files"]), {PHOTO})
            self.assertFalse((self.folder/"objects"/("b"*32+".jpg")).exists())

    def test_pilot_summary_must_match_exact_selected_files(self):
        self.photo_import()
        def summary(tag, scope):
            return dict(user_id=str(self.owner), source="photos", data_type="album", name=tag,
                        item_id=tag, collected_at=AT, extra=dict(photo_inventory=scope))
        rows = [summary("Fresh album",sha256(PHOTO.encode()).hexdigest()),
                summary("Prior full library album",None), summary("Other sample","a"*64)]
        report = dict(user_id=str(self.owner), source="chatgpt", item_id="current", data_type="personality_v4",
                      detail=json.dumps(["e01",None,None,None,"did","Made a ceramic bowl."]),
                      extra=dict(import_id=self.job["import_id"]))
        with (patch.object(worker.Live, "records", side_effect=lambda owner,src,kinds: rows if src=="photos" else [report]),
              patch("prepare_internal_recall._images", return_value=[])):
            run = worker.prepare_job(self.project, self.folder, self.job)
        text = (run/"evidence.json").read_text()
        self.assertIn("Fresh album",text)
        self.assertNotIn("Prior full library album",text)
        self.assertNotIn("Other sample",text)

    def test_optional_place_retries_do_not_hold_a_complete_photo_inventory(self):
        self.photo_import()
        self.rewrite(encoded(dict(json.loads(self.original), places_still_to_look_up=1)))
        sources, _ = worker.current(self.project, self.folder, self.job, export=True)
        self.assertIn("photos", sources)

    def test_idle_watcher_polls_only_the_queue(self):
        self.project.pending.return_value = None
        stop = worker.threading.Event()
        with patch.object(stop, "wait", side_effect=lambda delay: stop.set()), \
                patch.object(self.project, "session") as session, patch.object(worker, "prepare_job") as prepare:
            worker.watch(self.project, stop=stop)
        self.project.pending.assert_called_once()
        self.project.files.assert_not_called()
        session.assert_not_called()
        prepare.assert_not_called()

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        quiet = redirect_stdout(StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        root = Path(scratch.name)
        self.owner = uuid4()
        self.job = dict(import_id=str(uuid4()), revision="a"*64)
        (root/"scope.json").write_text(json.dumps(dict(owner_id=str(self.owner), project="x"*20)))
        (root/"owner.key").write_bytes(b"s"*32)
        (root/"owner.key").chmod(0o600)
        self.enterContext(patch.object(worker, "published_names", return_value=None))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))
        self.project = worker.Project(root)
        # This synthetic Project replaces the database and the owner reservation together.
        self.enterContext(patch.object(self.project, "mac_job"))
        self.folder = worker.job_folder(self.project.root, self.job)
        self.folder.mkdir()
        self.db = MagicMock()
        self.db.execute.return_value.fetchone.return_value = (worker.card_delivery.SELECTION,)
        self.committed = False

        @contextmanager
        def connection(*,write=False):
            yield self.db
            self.committed = write

        self.project.connection = connection
        self.project.pending = MagicMock(return_value=self.job)
        self.project.files = MagicMock(return_value={})

    def test_source_inventory_scopes_both_controls_to_the_owner(self):
        db = MagicMock()
        scope = MagicMock()
        root = f"{self.owner}/{uuid4()}"
        scope.fetchone.return_value = (root,)
        db.execute.side_effect = [scope, [(worker.ex.IMPORT,"v",3)]]
        self.assertEqual(self.project.control_files(db), {worker.ex.IMPORT:["v",3]})
        self.assertEqual(self.project.storage.root, root)
        query, params = db.execute.call_args.args
        self.assertIn("name in (%s, %s)", query)
        self.assertEqual(params, tuple(f"{self.owner}/{n}" for n in (worker.ex.IMPORT,worker.ex.DECISION)))

    def test_no_job_no_export(self):
        self.project.pending.return_value = None
        with patch.object(worker, "prepare_job") as prep:
            worker.drain(self.project)
            prep.assert_not_called()

    def test_dispatch_guard_rechecks_and_latches_a_superseded_job(self):
        guard = worker.send_guard(self.project, self.job)
        with patch("personality_worker.time.monotonic",return_value=10):
            guard()
            guard()
            self.assertEqual(self.project.pending.call_count,1)
        self.project.pending.return_value = None
        with patch("personality_worker.time.monotonic",return_value=21), self.assertRaises(worker.NotReady):
            guard()
        self.project.pending.return_value = self.job
        with self.assertRaises(worker.NotReady):
            guard()

    def test_changed_manifest_retires_stale_export_for_rebuild(self):
        with patch.object(worker,"prepare_job",side_effect=worker.Rebuild("test")), self.assertRaises(worker.Rebuild):
            worker.drain(self.project)
        self.assertFalse(self.folder.exists())
        self.assertEqual(len(list(self.project.root.glob("superseded-*"))),1)

    def test_agent_contains_no_secrets_or_user_identifier(self):
        with patch.object(worker.shutil,"which",return_value="/usr/bin/tool"):
            content = worker.launch_agent(self.project)
        self.assertNotIn(str(self.owner).encode(),content)
        self.assertNotIn(b"WRITTEN_DATABASE_URL",content)
        self.assertIn("--watch", plistlib.loads(content)["ProgramArguments"])

    def test_different_project_rejected_before_connecting(self):
        with patch.dict("os.environ", WRITTEN_DATABASE_URL="postgresql://fake@db.other.supabase.co/db"), \
                patch.object(worker.psycopg,"connect") as connect, self.assertRaises(worker.NotReady):
            worker.database(self.project.project)
        connect.assert_not_called()

    def test_replaced_image_cannot_use_cached_bytes(self):
        name = "b"*32+".jpg"
        worker.ex._save(self.folder/"anchor.json",dict(job=self.job,files={name:["old",12]}))
        with self.assertRaises(worker.NotReady):
            worker.objects_for(self.project, self.folder, self.job,{name:["new",12]})

    def test_changed_marker_not_treated_as_refresh(self):
        name = worker.ex.IMPORT
        worker.ex._save(self.folder/"anchor.json",dict(job=self.job,files={name:["old",2]}))
        (self.folder/"objects").mkdir()
        (self.folder/"objects"/name).write_text("{}")
        self.project.download = lambda dest, name: dest.write_text('{"change":1}')
        with self.assertRaises(worker.NotReady):
            worker.objects_for(self.project, self.folder, self.job,{name:["new",12]})

    def photo_import(self):
        from PIL import Image
        remote = Fake()
        stream = BytesIO()
        Image.new("RGB", (4, 4), "blue").save(stream, "JPEG")
        scoped = dict(remote.manifest, selection=worker.PILOT_PHOTO_POLICY, count=len(remote.manifest["photos"]))
        self.original = encoded(dict(scoped, written_at=AT))
        self.rewritten = encoded(dict(scoped, written_at="2025-02-03T04:05:07.123Z"))
        self.data = {MANIFEST: self.original, PHOTO: stream.getvalue(),
                     worker.ex.IMPORT: encoded(dict(remote.marker, owner_id=str(self.owner)))}
        self.version = "initial"
        self.project.files.side_effect = lambda db: {
            k: [self.version if k == MANIFEST else "unchanged", len(v)] for k, v in self.data.items()}
        self.project.check_transfer = MagicMock(side_effect=lambda job, files: self.project.files(self.db))
        self.project.download = lambda path, name: path.write_bytes(self.data[name])
        links = [dict(user_id=str(self.owner), source=s, connected_at=AT) for s in ("photos", "chatgpt")]
        live = patch.multiple(worker.Live, collaborator=lambda view, owner: True,
                              has_choice=lambda view, owner: False,
                              connections=lambda view, owner, selected: links,
                              records=lambda *args: [], image_names=lambda *args: {PHOTO})
        live.start()
        self.addCleanup(live.stop)

    def rewrite(self, content):
        self.version = "refreshed"
        self.data[MANIFEST] = content

    def test_previsibility_jobs_and_cached_responses_cannot_resume(self):
        previous = sha256(_json(self.job).encode()).hexdigest()
        self.assertNotEqual(self.folder, self.project.root/("run-" + previous))
        old_key = hmac.digest(self.project.key.read_bytes(),
                              self.owner.bytes + self.project.project.encode(), "sha256")
        self.assertNotEqual(self.project.cache_secret, old_key)
        self.photo_import()
        old = json.loads(self.original)
        del old["visibility"]
        self.rewrite(encoded(old))
        self.project.download = MagicMock(side_effect=self.project.download)
        with self.assertRaisesRegex(ValueError, "visible-only"):
            worker.current(self.project, self.folder, self.job, export=True)
        self.assertNotIn(PHOTO, [call.args[1] for call in self.project.download.call_args_list])
        self.assertFalse((self.folder/"anchor.json").exists())
        # Even an existing local anchor must pass the same gate before reuse.
        objects = self.folder/"objects"
        objects.mkdir()
        for name, raw in self.data.items():
            (objects/name).write_bytes(raw)
        worker.ex._save(self.folder/"anchor.json", dict(job=self.job, files=self.project.files(None)))
        with self.assertRaisesRegex(ValueError, "visible-only"):
            worker.prepare_job(self.project, self.folder, self.job)

    def test_empty_visible_inventory_keeps_nonphoto_evidence_only(self):
        self.photo_import()
        self.rewrite(encoded(dict(visibility="visible-only-v1", selection=worker.PILOT_PHOTO_POLICY,
                                 count=0, photos=[], photos_still_to_upload=0)))
        report = dict(user_id=str(self.owner), source="chatgpt", item_id="current", data_type="personality_v4",
                      detail=json.dumps(["e01",None,None,None,"did","Tried making a ceramic bowl."]),
                      extra=dict(import_id=self.job["import_id"]))
        stale = dict(user_id=str(self.owner), source="photos", data_type="photo_label",
                     name="Old label", item_id="old", extra={})
        def rows(owner, source, kinds):
            return [row for row in (report, stale) if row["source"] == source]
        with patch.object(worker.Live, "records", side_effect=rows):
            run = worker.prepare_job(self.project, self.folder, self.job)
        proof = json.loads((run/"proof.json").read_bytes())
        self.assertEqual(proof["cards_by_source"], {"photos":0, "chatgpt":1})
        self.assertFalse((self.folder/"objects"/PHOTO).exists())
        self.assertNotIn("Old label", (run/"evidence.json").read_text())

    def test_export_uses_only_visible_rows_even_if_hidden_upload_is_missing(self):
        self.photo_import()
        hidden = "b"*32 + ".jpg"
        root = json.loads(self.original)
        root["photos"].append(dict(file=hidden, kind="saved", metadata={"hidden": True}))
        self.rewrite(encoded(root))
        worker.current(self.project, self.folder, self.job, export=True)
        receipt = json.loads((self.folder/"export"/"photo-receipt.json").read_bytes())
        self.assertEqual(set(receipt["files"]), {PHOTO})
        self.assertEqual(receipt["missing"], [])

    def test_paged_manifest_pins_only_published_pages(self):
        self.photo_import()
        self.project.verifier = None
        root = json.loads(self.original)
        page = encoded(root.pop("photos"))
        name = "manifest-" + sha256(page).hexdigest() + ".json"
        self.data[name] = page
        self.rewrite(encoded(dict(root, schema="written-photo-manifest-v2", count=1,
                                  pages=[dict(file=name, count=1)])))
        worker.current(self.project, self.folder, self.job, export=True)
        saved = json.loads((self.folder/"export"/"photos"/MANIFEST).read_bytes())
        self.assertEqual(saved["photos"], json.loads(page))
        self.data["manifest-" + "b"*64 + ".json"] = b"[]"
        worker.current(self.project, self.folder, self.job)
        del self.data[name]
        with self.assertRaises(worker.Rebuild):
            worker.current(self.project, self.folder, self.job)

    def test_identical_rewrite_before_initial_anchor(self):
        self.photo_import()
        download = self.project.download
        def rewrite_after_download(path, name):
            download(path, name)
            if name == MANIFEST:
                self.rewrite(self.original)
        self.project.download = rewrite_after_download
        _, files = worker.current(self.project, self.folder, self.job, export=True)
        self.assertEqual(files[MANIFEST], ["refreshed", len(self.original)])
        self.assertEqual(json.loads((self.folder/"anchor.json").read_bytes())["files"], files)
        self.project.check_transfer.assert_any_call(self.job, files)

    def test_transfer_accepts_only_timestamp_change_and_stages_verified_bytes(self):
        self.photo_import()
        download = self.project.download
        def rewrite_during_photo(path, name):
            download(path, name)
            if name == PHOTO:
                self.rewrite(self.rewritten)
        self.project.download = rewrite_during_photo
        _, files = worker.current(self.project, self.folder, self.job, export=True)
        self.assertEqual(files[MANIFEST], ["refreshed", len(self.rewritten)])
        self.assertEqual((self.folder/"objects"/MANIFEST).read_bytes(), self.rewritten)
        self.assertEqual((self.folder/"export"/"photos"/MANIFEST).read_bytes(), self.rewritten)
        self.assertEqual(worker.current(self.project, self.folder, self.job)[1], files)

    def test_older_anchor_and_receipt_remain_valid_after_timestamp_size_change(self):
        self.photo_import()
        worker.current(self.project, self.folder, self.job, export=True)
        self.rewrite(self.rewritten)
        for _ in range(2):
            _, files = worker.current(self.project, self.folder, self.job)
            self.assertEqual(files[MANIFEST], ["refreshed", len(self.rewritten)])
        self.assertEqual((self.folder/"objects"/MANIFEST).read_bytes(), self.original)
        self.assertEqual((self.folder/"export"/"photos"/MANIFEST).read_bytes(), self.original)

    def test_refresh_between_anchor_creation_and_export(self):
        self.photo_import()
        objects_for = worker.objects_for
        def refresh(*args):
            inventories = objects_for(*args)
            self.rewrite(self.rewritten)
            return inventories
        with patch.object(worker, "objects_for", refresh):
            _, files = worker.current(self.project, self.folder, self.job, export=True)
        self.assertEqual(files[MANIFEST], ["refreshed", len(self.rewritten)])
        self.assertEqual(worker.current(self.project, self.folder, self.job)[1], files)

    def test_real_change_during_transfer_never_anchors(self):
        self.photo_import()
        download = self.project.download
        def change_during_photo(path, name):
            download(path, name)
            if name == PHOTO:
                self.rewrite(self.original.replace(b"screenshot", b"captured"))
        self.project.download = change_during_photo
        with self.assertRaises(worker.Rebuild):
            worker.current(self.project, self.folder, self.job, export=True)
        self.assertFalse((self.folder/"anchor.json").exists())
        self.assertFalse((self.folder/"export").exists())

    def test_changed_manifest_content_or_unconfirmed_version_cannot_pass(self):
        self.photo_import()
        worker.current(self.project, self.folder, self.job, export=True)
        self.rewrite(self.rewritten.replace(b"screenshot", b"captured"))
        with self.assertRaises(worker.Rebuild):
            worker.current(self.project, self.folder, self.job)
        self.rewrite(self.rewritten)
        self.project.check_transfer.side_effect = lambda job, files: dict(files, **{PHOTO:["changed",1]})
        with self.assertRaises(worker.NotReady):
            worker.current(self.project, self.folder, self.job)

    def test_refresh_after_current_requires_new_locked_snapshot_before_publish(self):
        self.db.execute.return_value.fetchone.return_value = (True,)
        self.photo_import()
        _, files = worker.current(self.project, self.folder, self.job, export=True)
        self.rewrite(self.rewritten)
        self.publish = MagicMock()
        self.db.execute.return_value.rowcount = 1
        self.project.pending.reset_mock()
        self.finish(files)
        self.publish.assert_called_once()
        # Card selection checks its input generation before the final locked verification.
        self.assertEqual(self.project.pending.call_count, 3)
        self.project.pending.assert_called_with(self.db, lock=True)

    def test_real_change_after_current_cannot_publish(self):
        self.photo_import()
        _, files = worker.current(self.project, self.folder, self.job, export=True)
        self.rewrite(self.original.replace(b"2025-02-03", b"2025-02-04"))  # Also changes photo date.
        self.publish = MagicMock()
        with self.assertRaises(worker.Rebuild):
            self.finish(files)
        self.publish.assert_not_called()
        self.assertFalse((self.project.root/"latest.json").exists())

    def finish(self, files=None, questions=None, cities=("Madrid",)):
        def seal(**kw):
            kw["output"].mkdir()
            proof = dict(chatgpt_import_id=self.job["import_id"], review_mode=worker.DIRECT)
            import direct_claims
            import run_sol_analysis as sol
            evidence = [dict(id=f"secret{i}", source="photos", action="Camera capture",
                             context=f"PRIVATE travel note for {city}", event=f"trip{i}",
                             date="2025-01-01") for i,city in enumerate(cities)]
            job = direct_claims.investigation(evidence)
            raw = dict(findings=[dict(target="city", name=city, original=city, parent="",
                                evidence=[dict(role="diagnostic",ids=[i])], reason="Travel photo.")
                                for i,city in enumerate(cities,1)])
            result = sol._validate(job,raw)
            direct_claims.bind(job,result,dict(request="a"*64,response_sha256=worker.swipe_receipts.digest(raw)))
            items = {f"c{i}":item for i,item in enumerate(result["items"])}
            payload = json.dumps(dict(questions=questions or [],model=worker.swipe_receipts.MODEL,review_mode=worker.DIRECT,
                investigation=result["investigation"],
                claims=[dict(item["claim"],id=k,draft_key=k,ontology=item["annotation"]) for k,item in items.items()],
                eligibility={k:item["entry"] for k,item in items.items()},evidence=evidence)).encode()
            (kw["output"]/"predictions.json").write_bytes(payload)
            return self.owner,proof,sha256(payload).hexdigest()

        with patch.object(worker,"verified_receipt",side_effect=seal), \
                patch.object(worker,"current",return_value=(set(),files or {})), \
                patch.object(worker,"_publish",self.publish):
            worker.finish(self.project,self.folder,self.job)

    def test_origin_attaches_only_to_exact_completed_private_review(self):
        self.publish = MagicMock()
        self.db.execute.return_value.rowcount = 1
        self.db.execute.return_value.fetchone.return_value = (True,)
        place = worker.origin_match.Origin("Córdoba", "AR")
        with patch.object(worker.origin_match, "agreed_city", return_value=place) as match:
            self.finish()
        evidence, guard = match.call_args.args
        self.assertEqual([r["id"] for r in evidence], ["secret0"])
        self.assertTrue(callable(guard))
        calls = [call.args for call in self.db.execute.call_args_list]
        self.assertIn("private.publish_personality_claims", calls[-2][0])
        statement, args = calls[-1]
        self.assertIn("private.personality_claim_reports set origin_city", statement)
        self.assertEqual(args, ("Córdoba", "AR", self.owner, self.job["import_id"], self.job["revision"], calls[-2][1][3]))
        self.assertTrue(self.committed)

    def test_question_queue_is_private_ordered_and_bound_to_the_final_revision(self):
        self.publish = MagicMock()
        self.db.execute.return_value.rowcount = 1
        self.db.execute.return_value.fetchone.return_value = (True,)
        policy = worker.card_delivery.policy
        self.finish(questions=[],cities=("Madrid","Oslo"))
        self.assertTrue(self.committed)
        (statement, args), = [call.args for call in self.db.execute.call_args_list
                              if "private.replace_personality_questions" in call.args[0]]
        final = self.db.execute.call_args.args
        self.assertIn("private.publish_personality_claims", final[0])
        self.assertCountEqual([row["label"] for row in final[1][4].obj], ["Madrid","Oslo"])
        self.assertIn("private.replace_personality_questions",statement)
        self.assertEqual(args[:3],(self.owner, self.job["import_id"], self.job["revision"]))
        rows = args[3].obj
        questions = json.loads((self.folder/"reviewed-deck.json").read_text())["questions"]
        self.assertCountEqual([q["question"] for q in questions],
                              ["Have you ever been to Madrid?", "Have you ever been to Oslo?"])
        self.assertEqual([r["id"] for r in rows],[q["id"] for q in questions])
        self.assertTrue(all(set(r)=={"id","question","concept_key","provenance","category","policy_version"}
                            for r in rows))
        self.assertNotIn("PRIVATE",json.dumps(rows))
        for r in rows:
            p = r["provenance"]
            worker.swipe_receipts.verify(p,self.owner,self.job["import_id"],r["id"],r["question"])
            self.assertEqual(p["stage"],"sealed")
            self.assertEqual(p["request_sha256"],"a"*64)
            self.assertNotIn("additional_reviews", p)
            self.assertEqual(p["selection"],policy.VERSION)
            self.assertEqual(p["prediction_sha256"],args[4])
        self.assertEqual([r["concept_key"] for r in rows],
                         [concept_key(q["question"]) for q in questions])
        path = self.folder/"sealed"/"predictions.json"
        self.assertEqual(args[4],sha256(path.read_bytes()).hexdigest())
        with self.assertRaises(worker.NotReady):
            worker.focused_deck(self.folder,"0"*64,lambda:None)

    def test_claims_without_cards_still_reach_memories(self):
        self.publish = MagicMock()
        self.db.execute.return_value.rowcount = 1
        self.db.execute.return_value.fetchone.return_value = (True,)
        policy = worker.card_delivery.policy
        with patch.object(policy,"select",return_value=dict(version=policy.VERSION, questions=[],
                                                           ontology=dict(rows=[]))) as model:
            self.finish(questions=[])
        model.assert_called_once()
        self.assertEqual(len(model.call_args.args[0]["claims"]),1)
        self.assertTrue(self.committed)
        self.assertIn("private.publish_personality_claims", self.db.execute.call_args.args[0])
        self.assertEqual(len(self.db.execute.call_args.args[1][4].obj), 1)

    def test_rejected_empty_deck_rolls_back_the_entire_job(self):
        self.publish = MagicMock()
        self.db.execute.return_value.rowcount = 1
        self.db.execute.return_value.fetchone.return_value = (False,)
        policy = worker.card_delivery.policy
        with patch.object(policy,"select",return_value=dict(version=policy.VERSION, questions=[],
                                                           ontology=dict(rows=[]))), self.assertRaises(worker.NotReady):
            self.finish(questions=[])
        self.assertFalse(self.committed)
        self.assertEqual(self.db.execute.call_args.args[1][3].obj,[])
        self.assertFalse((self.project.root/"latest.json").exists())

    def test_broken_question_never_blooms(self):
        self.publish = MagicMock()
        with self.assertRaises(worker.NotReady):
            self.finish(questions=[dict(answers=[True,False], bindings=[], evidence_ids=[])])
        self.publish.assert_not_called()
        self.assertFalse(self.committed)

    def test_changed_job_never_publishes(self):
        self.publish = MagicMock()
        self.project.pending.return_value = dict(self.job,revision="f"*64)
        with self.assertRaises(worker.NotReady):
            self.finish()
        self.publish.assert_not_called()
        self.assertFalse(self.committed)

    def test_failed_or_racing_receipt_rolls_back_then_retries(self):
        self.db.execute.return_value.fetchone.return_value = (True,)
        self.publish = MagicMock(side_effect=ValueError("stale"))
        with self.assertRaises(ValueError):
            self.finish()
        self.assertFalse(self.committed)
        self.publish = MagicMock()
        self.db.execute.return_value.rowcount = 0
        with self.assertRaises(worker.NotReady):
            self.finish()
        self.assertFalse(self.committed)
        self.assertFalse((self.project.root/"latest.json").exists())
        self.db.execute.return_value.rowcount = 1
        self.finish()
        self.assertTrue(self.committed)
        self.assertEqual(json.loads((self.project.root/"latest.json").read_text()),self.job)


if __name__ == "__main__":
    unittest.main()
