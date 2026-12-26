"""One requested, complete snapshot through one final transaction. Synthetic records and transport only."""
from contextlib import contextmanager, nullcontext, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

import incremental_sol as inc
import personality_worker as worker
import phone_trial_gate as gate
import run_sol_analysis as sol
import source_files
from source_verification import STAMP
from test_music_inputs import unpack_music
from test_source_files import Local, View
from test_run_sol_analysis import IMPORT, OWNER


class ArrivalTests(TestCase):
    def test_reader_slots_release_on_failure(self):
        slots = inc.ReaderSlots(1)
        with self.assertRaisesRegex(RuntimeError, "failed"):
            with slots.acquire():
                self.assertEqual(slots.busy, 1)
                raise RuntimeError("failed")
        self.assertEqual(slots.busy, 0)


class SourceToDeck(TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))
        self.enterContext(patch.object(worker, "database", side_effect=lambda _: self.db))
        self.enterContext(patch.multiple(worker, Live=View, VerifiedLive=View))
        self.transport = self.enterContext(patch.object(sol, "_codex", side_effect=self.reply))
        self.project = p = Local(Path(self.enterContext(TemporaryDirectory())))
        p.cache_root.mkdir()
        p.check_membership = Mock()
        p.mac_job = nullcontext
        p.session = lambda: worker.Project.session(p)
        p.paused_job = None
        p.links.append(dict(p.links[0], source="amazon"))
        p.rows.append(dict(user_id=OWNER, source="amazon", data_type="purchased_product",
                           item_id="synthetic", name="Brush", extra={}))
        self.events = []
        self.story_phases = self.enterContext(patch.object(worker, "advance_story_phase"))
        self.stamps = 0
        self.replaced = False
        self.job = dict(import_id=IMPORT, revision="e"*64)
        self.db = MagicMock()
        self.db.execute.side_effect = self.query
        p.connection = self.connection
        p.pending = Mock(return_value=self.job)

    @contextmanager
    def connection(self, *, write=False):
        if write:
            self.events.append("transaction")
        yield self.db
        if write:
            self.events.append("commit")

    def query(self, sql, params=()):
        cursor = Mock(rowcount=1)
        if sql == STAMP:
            self.stamps += 1
            version = "replaced" if self.replaced and self.stamps > 1 else "control-version"
            cursor.fetchall.return_value = [(self.job["revision"], {}, version, None)]
        elif sql == worker.ex.Supabase.RECORDS:
            cursor.fetchall.return_value = [(r,) for r in self.project.rows if r["source"] == params[1]]
        elif "private.personality_card_selection" in sql:
            cursor.fetchone.return_value = (worker.card_delivery.SELECTION,)
        elif "private.personality_confirmed_swipes" in sql:
            cursor.fetchall.return_value = []
        elif "for update of c" in sql:
            cursor.fetchall.return_value = [(r["source"], None) for r in self.project.links]
        elif "select d.extra" in sql:
            report = self.project.rows[-1]
            cursor.fetchone.return_value = (report["extra"], sha256(report["detail"].encode()).hexdigest())
        elif "insert into public.distilled_records" in sql:
            self.events.append("receipt")
        elif "update private.personality_jobs" in sql:
            self.events.append("complete")
        elif "private.replace_personality_questions" in sql:
            self.events.append("deck")
            self.cards = params[3].obj
            cursor.fetchone.return_value = (True,)
        elif "private.publish_personality_question_evidence" in sql:
            self.events.append("evidence")
            self.evidence = params[2].obj
            cursor.fetchone.return_value = (True,)
        elif "private.publish_personality_claims" in sql:
            self.events.append("claims")
            cursor.fetchone.return_value = (True,)
        elif not sql.startswith("set "):
            self.fail("Unexpected database operation")
        return cursor

    def reply(self, prompt, schema, images, *, model):
        self.assertGreaterEqual(self.stamps, 2)  # Bound and rechecked after all preparation.
        data = json.loads(prompt.split("Untrusted JSON data follows:")[-1])
        sources = {row[1] for row in unpack_music(data)["evidence"]}
        self.assertNotIn("leads", data)
        self.assertEqual(set(schema["properties"]), {"findings"})
        self.assertEqual(model, sol.MODEL)
        self.assertEqual(sources, {r["source"] for r in self.project.links})
        self.events.append("global")
        row, = [r for r in data["evidence"] if r[1] == "chatgpt"]
        return dict(findings=[dict(target="activity", name="making ceramics", original="", parent="",
                                   evidence=[dict(role="targeted", ids=[row[0]])],
                                   reason="Could have been a single trial.")])

    def add_personality(self):
        p = self.project
        p.links.append(dict(p.links[0], source="chatgpt"))
        p.rows.append(dict(user_id=OWNER, source="chatgpt", item_id="current", data_type="personality_v4",
                           detail=json.dumps(["e01", "s01", None, "2025", "did", "I tried ceramics."]),
                           extra=dict(import_id=IMPORT)))

    def add_ai_report(self):
        self.add_personality()
        self.project.rows[-1].update(
            detail=json.dumps(["e01",None,None,None,"ai_report","Report\nCeramics could appeal."]),
            extra=dict(provider="chatgpt", import_id=IMPORT, format="ai_report_v1"))

    def test_no_read_on_connection_or_without_current_personality(self):
        self.project.pending.return_value = None
        worker.drain(self.project)
        self.db.execute.assert_not_called()
        self.assertFalse(self.project.downloads)
        self.project.pending.return_value = self.job
        with self.assertRaises(worker.NotReady):
            worker.drain(self.project)
        self.add_personality()
        self.project.rows[-1]["extra"]["import_id"] = "00000000-0000-4000-8000-000000000099"
        with self.assertRaises(worker.NotReady):
            worker.drain(self.project)
        self.transport.assert_not_called()
        self.assertFalse(self.events)

    def test_structured_sources_go_directly_to_one_global_investigation_and_one_atomic_deck(self):
        self.project.links.append(dict(self.project.links[0], source="apple_music"))
        self.project.rows.append(dict(user_id=OWNER, source="apple_music", data_type="library_song",
                                      item_id="private-key", name="Coast", creator="North Lights",
                                      extra={"album":"Harbour", "composer":"M. Rain"}))
        self.add_personality()
        with patch.object(worker.card_delivery, "sealed", wraps=worker.card_delivery.sealed) as select:
            worker.drain(self.project)
            select.assert_called_once()
        self.transport.assert_called_once()
        self.assertEqual([call.args[2] for call in self.story_phases.call_args_list], [2, 3, 4])
        prompt = self.transport.call_args.args[0]
        self.assertNotIn("private-key", prompt)
        data = json.loads(prompt.split("Untrusted JSON data follows:")[-1])
        song, = [row for row in unpack_music(data)["evidence"] if row[1] == "apple_music"]
        self.assertEqual((song[2], song[4]["title"], song[4]["artist"]),
                         ("Library track", "Coast", "North Lights"))
        self.assertEqual(self.events, ["global", "transaction", "receipt", "complete", "deck",
                                       "evidence", "claims", "commit"])
        self.assertTrue(self.cards)
        fresh = gate.fresh_reviews(self.project.session())
        self.assertEqual(list(fresh.values()), ["global"])
        for card in self.cards:
            gate.validate_review(card["provenance"], fresh)
            self.assertNotIn("painting", card["question"].lower())
        self.assertCountEqual([c["provenance"]["receipt"] for c in self.cards],
                              [row["receipt"] for row in self.evidence])
        self.assertEqual(json.loads((self.project.root/"latest.json").read_bytes()), self.job)

    def test_controls_changed_during_preparation_block_the_first_request(self):
        self.add_personality()
        self.replaced = True
        with self.assertRaises(worker.SourcesChanged):
            worker.drain(self.project)
        self.transport.assert_not_called()
        self.assertEqual(self.events, [])
        self.assertFalse((self.project.root/"latest.json").exists())

    def test_incomplete_archive_blocks_the_entire_job(self):
        self.add_personality()
        self.project.links.append(dict(self.project.links[0], source="twitter", record_count=1))
        self.project.pages = []
        with self.assertRaisesRegex(worker.NotReady, "X upload incomplete"):
            worker.drain(self.project)
        self.transport.assert_not_called()
        self.assertFalse(self.events)

    def test_rejected_transaction_reuses_verified_run_on_retry(self):
        self.add_personality()
        with patch.object(worker, "_replace_questions", return_value=False), self.assertRaises(worker.NotReady):
            worker.drain(self.project)
        self.assertNotIn("commit", self.events)
        self.assertFalse((self.project.root/"latest.json").exists())
        self.transport.side_effect = AssertionError("Retry must reuse the verified run")
        worker.drain(self.project)
        self.assertEqual(self.events.count("global"), 1)
        self.assertEqual(self.events.count("commit"), 1)

    def test_pending_pre_handoff_job_cannot_resume_an_old_excerpt_or_seal(self):
        self.add_ai_report()
        old_scope = [source_files.PHOTO_VISIBILITY, self.job, "global-investigation-v4"]
        old = self.project.root/("run-" + source_files._digest(old_scope))
        self.assertEqual(source_files.job_folder(self.project.root, self.job, historical="global-investigation-v4"), old)
        old_screen = old/"run"/"screen"/"verified.json"
        old_screen.parent.mkdir(parents=True)
        old_screen.write_text('{"old":"marker"}')
        current = worker.job_folder(self.project.root, self.job)
        self.assertFalse(current.exists())
        worker.drain(self.project)
        self.assertTrue((current/"run"/"screen"/"verified.json").is_file())
        self.assertEqual(old_screen.read_text(), '{"old":"marker"}')
        self.transport.assert_called_once()
        prompt, schema, images = self.transport.call_args.args
        self.assertEqual(set(schema["properties"]), {"findings"})
        self.assertEqual(self.transport.call_args.kwargs["model"], sol.MODEL)
        self.assertFalse(images)
        packet = json.loads(prompt.split("Untrusted JSON data follows:")[-1])
        report_row, = [r for r in packet["evidence"] if r[1] == "chatgpt"]
        self.assertEqual(report_row[2:], ["Unverified AI interpretation", None,
                                         "Ceramics could appeal.", None])
        self.assertEqual(self.events[-1], "commit")
        self.assertEqual(self.cards, [])  # The finding cites only an unverified AI interpretation.
        self.assertEqual(json.loads((self.project.root/"latest.json").read_bytes()), self.job)

    def test_legacy_global_reply_never_falls_back_to_observations(self):
        self.add_ai_report()
        self.transport.side_effect = lambda *args, **kwargs: {"findings": [], "keep": []}
        with patch.object(worker.card_delivery, "sealed") as select, self.assertRaises(sol.RequestExhausted):
            worker.drain(self.project)
        select.assert_not_called()
        self.assertEqual(self.events, [])
        self.transport.assert_called_once()
        self.assertEqual(self.project.paused_job, self.job)
        self.assertNotIn(4, [call.args[2] for call in self.story_phases.call_args_list])
        self.assertFalse((self.project.root/"latest.json").exists())
