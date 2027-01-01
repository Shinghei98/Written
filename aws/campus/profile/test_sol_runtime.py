"""Network-free worker tests with the real request encoder and graph compiler."""
import json
from io import BytesIO
import os
from threading import Barrier, Event, local
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from test_sol_publication import accepted, empty, fixtures, hint, ticket
import profile_worker
import sol_runtime as runtime
import test_profile_job

ENV = dict(WRITTEN_PROFILE_MODE=runtime.sol_student.SOL_PIPELINE, WRITTEN_STUDENT_SOL="breadth-v1",
           WRITTEN_PROFILE_OPENAI_PROJECT="offline-project", WRITTEN_PROFILE_OPENAI_API_KEY="fixture")


class StudentPricing(TestCase):
    def test_per_receipt_ceil_uncached_and_long_context(self):
        for inputs, outputs, sol, luna in [
            (1, 1, 14, 1), (111, 222, 2687, 135),
            (272_000, 1, 598_411, 29_921), (272_001, 1, 1_196_821, 59_842),
        ]:
            for model, expected in [(runtime.anchor_reader.SOL, sol), (runtime.anchor_reader.LUNA, luna)]:
                usage = dict(input_tokens=inputs, output_tokens=outputs, cached_input_tokens=inputs)
                self.assertEqual(runtime._cost_microdollars(model, usage), expected)
        for model, outputs, maximum in [(runtime.anchor_reader.SOL, 32_000, 5_148_000),
                                        (runtime.anchor_reader.LUNA, 8192, 237_759)]:
            self.assertEqual(runtime._cost_microdollars(model,
                dict(input_tokens=1_050_000, output_tokens=outputs)), maximum)

    def test_invalid_or_empty_cost_cannot_settle(self):
        for model, limit in [(runtime.anchor_reader.SOL, 32_000), (runtime.anchor_reader.LUNA, 8192)]:
            for usage in (None, {}, {"input_tokens": 1}, {"output_tokens": 1},
                          *(dict(input_tokens=i, output_tokens=o, cached_input_tokens=c)
                            for i, o, c in [(0, 0, 0), (0, 1, 0), (1, 0, 0), (True, 1, 0), (1, True, 0),
                                            (1, 1, True), (1, 1, -1), (1, 1, 2), (1.0, 1, 0), (1, 1.0, 0),
                                            (1_050_001, 1, 0), (1, limit + 1, 0)])):
                with self.subTest(model=model, usage=usage), self.assertRaises(ValueError):
                    runtime._cost_microdollars(model, usage)
        with self.assertRaises(ValueError):
            runtime._cost_microdollars("other", dict(input_tokens=1, output_tokens=1))


class StudentWorker(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,ENV,clear=True))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("network")))
        self.enterContext(patch.object(profile_worker,"PIPELINE",ENV["WRITTEN_PROFILE_MODE"]))
        self.source = {"id":"amazon","cards":fixtures()}
        self.stage = self.enterContext(patch.object(runtime.sol_evidence, "source_stage", return_value=self.source))
        self.send = self.enterContext(patch.object(runtime.anchor_reader,"_submit",side_effect=self.submit))
        self.owner = str(uuid4())
        self.data = dict(ticket(self.owner,str(uuid4()),"a"*64), sol_history=[],sol_spent=0,
                         kind="source",source="amazon",sources=["amazon"])
        self.store = Mock()
        self.store.sol_preview.return_value = True
        self.interrupt = self.mismatch = False
        self.store.guard.return_value = self.store.sol_reserve.return_value = self.store.complete.return_value = True
        self.store.directory.return_value = None
        self.store.take.side_effect = lambda:dict(ticket=str(uuid4()),data=self.data)
        self.storage = Mock()
        self.legacy = Mock(side_effect=AssertionError("legacy path"))

    def run_once(self):
        return profile_worker.run_once(self.store,self.storage,check=self.legacy,provider_factory=self.legacy)

    def costs(self):
        return [c.args[1:] for c in self.store.guard.call_args_list if "_cost:" in c.args[1]]

    def test_student_sol_settles_once_without_changing_the_route_units(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        outcome = self.run_once()
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(self.costs(), [("sol_cost:1", 2687)])
        self.assertEqual(self.store.complete.call_args.args[1]["sol_units"],
                         111 * runtime.engine.INPUT_RATE + 222 * runtime.engine.OUTPUT_RATE)

    def test_global_ticket_settles_each_luna_before_the_next_send_then_sol(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        self.data = dict(ticket(self.owner,str(uuid4()),"b"*64), sol_history=[], sol_spent=0)
        def stages(data, storage, guard, *, reserve, record, parallel):
            self.assertIsNone(parallel)
            for i in (1, 2):
                self.assertEqual(len(self.costs()), i - 1)
                self.assertTrue(reserve(self.owner, i, model=runtime.anchor_reader.LUNA,
                                        image_count=25, max_output_tokens=8192, body_bytes=100))
                self.assertTrue(record(self.owner, i, {"request":i}, dict(input_tokens=i, output_tokens=1)))
            return [self.source, dict(id="combined",cards=[hint()])], dict(provider="chatgpt",detail_sha256="d"*64)
        with patch.object(runtime.sol_evidence, "full_stages", side_effect=stages):
            outcome = self.run_once()
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["usage"]["calls"], 3)
        self.assertEqual(self.costs(), [("luna_cost:1", 1), ("luna_cost:2", 1), ("sol_cost:3", 2687)])
        self.assertEqual([c.args[1] for c in self.store.guard.call_args_list
                          if c.args[1] == "send" or "_cost:" in c.args[1]],
                         ["send", "luna_cost:1", "send", "luna_cost:2", "sol_cost:3"])

    def parallel_photos(self, count, guard, respond):
        os.environ.update(WRITTEN_PROFILE_STUDENT_SCHEMA="student_private", WRITTEN_STUDENT_LUNA_WORKERS="4")
        data, archive = test_profile_job.snapshot(count)
        self.data = dict(data, pipeline=runtime.sol_student.SOL_PIPELINE, sol_policy=runtime.sol_student.SOL_POLICY,
                         sol_history=[], sol_spent=0)
        archive.release = Mock()
        self.storage.return_value = archive
        vocab = runtime.sol_evidence.filters.Vocabulary("square paint red".split(), (), ())
        vocab.names = set()
        self.enterContext(patch.object(runtime.sol_evidence, "_vocabulary", return_value=vocab))
        context = local()
        def authorize(ticket, action, phase=None):
            if action.startswith("luna_send:"):
                context.ordinal = int(action.split(":")[1])
            return guard(action, phase)
        def submit(body, *args, **kwargs):
            packet = json.loads(body)
            if packet["model"] == runtime.anchor_reader.SOL:
                return self.submit(body, *args, **kwargs)
            self.assertEqual(packet["model"], runtime.anchor_reader.LUNA)
            self.assertIs(packet["store"], False)
            count = len(packet["input"][0]["content"]) - 1
            ordinal = context.ordinal
            respond(ordinal)
            rows = [[i+1, "A square with red paint."] for i in range(count)]
            part = dict(type="output_text", text=json.dumps({"o": rows}))
            return dict(model=packet["model"], status="completed", store=False,
                        output=[dict(type="message", role="assistant", status="completed", content=[part])],
                        usage=dict(input_tokens=ordinal*1000, output_tokens=10))
        self.store.guard.side_effect = authorize
        self.send.side_effect = submit

    def test_four_luna_batches_overlap_settle_by_original_slot_then_one_sol(self):
        first_wave, second_finished = Barrier(4, timeout=10), Event()
        def guard(action, phase):
            if action == "luna_cost:2":
                second_finished.set()
            return True
        def respond(ordinal):
            if ordinal <= 4:
                first_wave.wait()
            if ordinal == 1:
                self.assertTrue(second_finished.wait(10))
        self.parallel_photos(101, guard, respond)
        outcome = self.run_once()
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["usage"], dict(calls=6, input_tokens=15111, output_tokens=272))
        self.assertEqual(self.send.call_count, 6)
        self.assertEqual([c.args[1] for c in self.store.guard.call_args_list if c.args[1].startswith("luna_send:")],
                         [f"luna_send:{i}" for i in range(1, 6)])
        costs = self.costs()
        self.assertLess(costs.index(("luna_cost:2", 226)), costs.index(("luna_cost:1", 116)))
        self.assertCountEqual(costs[:-1], [(f"luna_cost:{i}", i*110+6) for i in range(1, 6)])
        self.assertEqual(costs[-1], ("sol_cost:6", 2687))
        self.store.sol_reserve.assert_called_once()
        self.store.complete.assert_called_once()

    def test_headroom_refusal_reduces_window_without_repeating_a_submission(self):
        blocked, sent = Event(), []
        def guard(action, phase):
            if action == "luna_send:2" and not blocked.is_set():
                blocked.set()
                return False
            if action.startswith("luna_send:"):
                self.assertEqual(len(sent), len(self.costs()))
            return True
        def respond(ordinal):
            sent.append(ordinal)
            self.assertTrue(blocked.wait(10))
        self.parallel_photos(101, guard, respond)
        self.assertEqual(self.run_once()["status"], "complete")
        self.assertEqual(sent, [1, 2, 3, 4, 5])
        self.assertEqual([c.args[1] for c in self.store.guard.call_args_list if c.args[1].startswith("luna_send:")],
                         [f"luna_send:{i}" for i in (1, 2, 2, 3, 4, 5)])

    def test_timeout_stops_queue_and_drains_inflight_receipts_before_hold(self):
        first_wave, failed = Barrier(4, timeout=10), Event()
        abort = runtime.Session._abort_luna
        def signal(session):
            abort(session)
            failed.set()
        def respond(ordinal):
            first_wave.wait()
            if ordinal == 3:
                raise TimeoutError()
            self.assertTrue(failed.wait(10))
        self.parallel_photos(126, lambda *_:True, respond)
        with patch.object(runtime.Session, "_abort_luna", signal), self.assertRaises(runtime.anchor_reader.ReaderError):
            self.run_once()
        self.assertEqual(self.send.call_count, 4)
        self.assertCountEqual(self.costs(), [(f"luna_cost:{i}", i*110+6) for i in (1, 2, 4)])
        self.assertEqual(self.store.guard.call_args.args[-1], "hold")
        self.store.sol_reserve.assert_not_called()
        self.store.complete.assert_not_called()
        self.storage.return_value.release.assert_called_once()

    def test_withdrawal_after_reservation_blocks_transport_and_publication(self):
        withdrawn = Event()
        def guard(action, phase):
            if action.startswith("luna_send:"):
                withdrawn.set()
            return action != "current" or not withdrawn.is_set()
        self.parallel_photos(101, guard, lambda _: self.fail("withdrawn"))
        with self.assertRaises((runtime.anchor_reader.ReaderError, profile_worker.Withdrawn, ValueError)):
            self.run_once()
        self.assertTrue(withdrawn.is_set())
        self.send.assert_not_called()
        self.store.sol_reserve.assert_not_called()
        self.store.complete.assert_not_called()
        self.assertEqual(self.store.guard.call_args.args[-1], "hold")

    def test_uncertain_luna_reservation_is_never_requested_again(self):
        def guard(action, phase):
            if action.startswith("luna_send:"):
                raise TimeoutError()
            return True
        self.parallel_photos(101, guard, lambda _: self.fail("unknown reservation"))
        with self.assertRaises((runtime.anchor_reader.ReaderError, ValueError)):
            self.run_once()
        self.assertEqual([c.args[1] for c in self.store.guard.call_args_list if c.args[1].startswith("luna_send:")],
                         ["luna_send:1"])
        self.send.assert_not_called()
        self.store.sol_reserve.assert_not_called()
        self.store.complete.assert_not_called()
        self.assertEqual(self.store.guard.call_args.args[-1], "hold")

    def test_rejected_sol_settlement_holds_without_retry_or_publication(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        self.store.guard.side_effect = lambda ticket, action, *args: action != "sol_cost:1"
        with self.assertRaises(profile_worker.Withdrawn):
            self.run_once()
        self.assertEqual(self.costs(), [("sol_cost:1", 2687)])
        self.assertEqual(self.store.guard.call_args.args[-1], "hold")
        self.send.assert_called_once()
        self.store.complete.assert_not_called()

    def test_luna_settlement_failure_prevents_reentry_and_further_sends(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        data = dict(ticket(self.owner,str(uuid4()),"b"*64), sol_history=[], sol_spent=0)
        for usage, calls in [(dict(input_tokens=1,output_tokens=3), 0),
                             (dict(input_tokens=1,output_tokens=1), 1)]:
            guard = Mock(side_effect=lambda action=None, *args: action != "luna_cost:1")
            s = runtime.Session(self.store, uuid4(), data, guard, active=lambda:True)
            def reserve(i, limit=2):
                return s.reserve(self.owner, i, model=runtime.anchor_reader.LUNA,
                                 image_count=1, max_output_tokens=limit, body_bytes=100)
            with self.assertRaises(ValueError):
                reserve(1, 8193)
            self.assertTrue(reserve(1))
            with self.assertRaises(ValueError):
                reserve(2)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    s.record(self.owner, 1, {"request":1}, usage)
            with self.assertRaises(ValueError):
                reserve(2)
            with self.assertRaises(ValueError):
                s.read(runtime.engine.BREADTH_PREFIX, {})
            self.assertEqual(sum(c.args == ("send",) for c in guard.call_args_list), 1)
            self.assertEqual(sum(c.args == ("luna_cost:1", 1) for c in guard.call_args_list), calls)
            self.assertEqual(s.usage["calls"], 0)

    def submit(self, body, timeout, key, project, *, stream=None):
        self.assertEqual((key,project), ("fixture","offline-project"))
        packet = json.loads(body)
        self.assertEqual(packet["model"], runtime.anchor_reader.SOL)
        self.assertIs(packet["store"],False)
        self.assertIn("written-breadth-1",packet["input"][0]["content"][0]["text"])
        self.assertEqual(self.store.sol_reserve.call_count, sum(
            json.loads(c.args[0])["model"] == runtime.anchor_reader.SOL for c in self.send.call_args_list))
        reply = accepted() if self.data.get("source") else empty()
        if os.environ.get("WRITTEN_PROFILE_STUDENT_SCHEMA") == "student_private":
            content, = packet["input"][0]["content"]
            self.assertIn("Inventory wire refs-v1", content["text"])
            self.assertNotIn("prompt_cache_options", packet)
            if self.data.get("source"):
                reply["inventory"]["claims"] = [
                    dict(r="interest", f="concept", b="focus", items=["6:1|Porcelain"])]
        text = json.dumps(reply)
        msg = dict(id="msg0", type="message",role="assistant",status="completed",
                   content=[dict(type="output_text",text=text)])
        result = dict(id="resp0", model=packet["model"],store=False,status="completed",
                      output=[msg],usage=dict(input_tokens=111,output_tokens=222))
        if stream is None:
            return result
        self.assertIs(packet["stream"], True)
        end = text.index(', "inventory":')
        frames = [dict(type="response.output_text.delta", item_id="msg0", output_index=0,
                       content_index=0, delta=part) for part in (text[:end-1], text[end-1:end])]
        if not self.interrupt:
            if self.mismatch:
                msg["content"][0]["text"] = text + " "
            frames.extend([dict(frames[0], delta=text[end:]), dict(type="response.completed", response=result)])
        def frame(item):
            return ("data: " + json.dumps(item) + "\n\n").encode()
        return stream.read(BytesIO(b"".join(map(frame, frames))))

    def test_publish_once_before_settlement_and_bind_final_plan(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        def accept(ticket, proposal):
            self.assertFalse(self.costs())
            self.assertFalse(self.store.complete.called)
            self.assertTrue(proposal["deck"]["root"])
            self.assertEqual(len(proposal["keys"]), len(proposal["deck"]["nodes"]))
            return True
        self.store.sol_preview.side_effect = accept
        self.run_once()
        self.store.sol_preview.assert_called_once()
        ticket, early = self.store.sol_preview.call_args.args
        final_ticket, report = self.store.complete.call_args.args
        self.assertEqual(ticket, final_ticket)
        self.assertEqual(early, {k: report[k] for k in ("deck","keys")})
        self.assertEqual(report["record"]["format"], "refs-v1")
        self.assertTrue(report["record"]["body"]["inventory"]["claims"])
        self.send.assert_called_once()

    def test_truncated_tail_holds_and_never_repeats_the_send(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        self.interrupt = True
        with self.assertRaises(runtime.anchor_reader.ReaderError):
            self.run_once()
        self.store.sol_preview.assert_called_once()
        self.store.complete.assert_not_called()
        self.send.assert_called_once()
        self.assertEqual(self.store.guard.call_args.args[-1], "hold")
        self.assertEqual(self.costs(), [])

    def test_mismatched_completed_response_cannot_settle_the_review(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        self.mismatch = True
        with self.assertRaises(runtime.anchor_reader.ReaderError):
            self.run_once()
        self.store.sol_preview.assert_called_once()
        self.store.complete.assert_not_called()
        self.assertEqual(self.store.guard.call_args.args[-1], "hold")
        self.send.assert_called_once()

    def test_preview_refused_does_not_publish_the_full_record_or_retry(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        self.store.sol_preview.return_value = False
        with self.assertRaises(runtime.anchor_reader.ReaderError):
            self.run_once()
        self.store.sol_preview.assert_called_once()
        self.store.complete.assert_not_called()
        self.assertEqual(self.store.guard.call_args.args[-1], "hold")
        self.send.assert_called_once()

    def test_hidden_branch_effect_change_fails_even_with_the_same_visible_graph(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        engine = runtime.engine
        original = engine._PlanTrace
        traces = []
        def trace(*args):
            result = original(*args)
            if traces:
                result.add(["stale binding"])
            traces.append(result)
            return result
        with patch.object(engine, "_PlanTrace", side_effect=trace):
            with self.assertRaisesRegex(ValueError, "Streamed interpretation changed"):
                self.run_once()
        self.assertEqual(len(traces), 2)
        self.store.sol_preview.assert_called_once()
        self.store.complete.assert_not_called()
        self.assertEqual(self.costs(), [("sol_cost:1",2687)])
        self.send.assert_called_once()

    def test_joint_early_publication_is_not_repeated_on_final_poll(self):
        os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"] = "student_private"
        data = dict(ticket(self.owner,str(uuid4()),"b"*64), sol_history=[], sol_spent=0)
        session = runtime.Session(self.store, uuid4(), data, Mock(return_value=True), active=lambda:True)
        session.used = True
        self.store.sol_joint.side_effect = [{"state":"waiting"},{"state":"complete","path":["skip"]}]
        session.preview({"root":1}, {})
        self.assertEqual(session.answer({"root":1}, {}), ["skip"])
        self.assertEqual([c.args[1] for c in self.store.sol_joint.call_args_list],
                         [dict(deck={"root":1}, keys={}), None])
        self.store.sol_preview.assert_not_called()
        with self.assertRaises(ValueError):
            session.preview({"root":1}, {})

    def test_source_then_joint_no_per_edge_database_or_model_requests(self):
        outcome = self.run_once()
        self.assertEqual(outcome["status"],"complete")
        self.assertLess(self.store.guard.call_count,12)
        self.storage.assert_not_called()
        report = self.store.complete.call_args.args[1]
        self.assertEqual(report["sol_units"],111*runtime.engine.INPUT_RATE+222*runtime.engine.OUTPUT_RATE)
        self.assertTrue(report["deck"]["root"])
        step = dict(owner=self.owner,run=self.data["import"],source="amazon",revision=self.data["revision"],
                    record=report["record"],path=["favourite","yes"])
        self.data = dict(ticket(self.owner,str(uuid4()),"b"*64),sol_history=[step],sol_spent=report["sol_units"])
        self.store.guard.reset_mock()
        stages = [self.source,dict(id="combined",cards=[hint()])]
        with patch.object(runtime.sol_evidence,"full_stages",
                          return_value=(stages,dict(provider="chatgpt",detail_sha256="d"*64))):
            outcome = self.run_once()
        self.assertLess(self.store.guard.call_count,16)
        self.assertEqual(outcome["status"],"complete")
        self.assertEqual(self.send.call_count,2)
        self.store.sol_joint.assert_not_called()
        self.assertIn("favourite",[c.get("sol_answer") for c in self.store.complete.call_args.args[1]["claims"]])
        self.storage.return_value.release.assert_called_once()
        self.assertEqual(self.costs(), [])

    def test_no_retry_or_publication_on_missing_reservation_or_interrupted_response(self):
        self.store.sol_reserve.return_value = False
        with self.assertRaises(runtime.anchor_reader.ReaderError):
            self.run_once()
        self.send.assert_not_called()
        self.store.sol_reserve.return_value = True
        self.store.sol_reserve.reset_mock()
        self.send.side_effect = TimeoutError
        with self.assertRaises(runtime.anchor_reader.ReaderError):
            self.run_once()
        self.send.assert_called_once()
        self.assertEqual(self.store.guard.call_args.args[-1],"hold")
        self.store.complete.assert_not_called()

    def test_no_jobs_with_admin_credential_or_wrong_grant(self):
        for invalid in (dict(OPENAI_ADMIN_KEY="fixture"),dict(WRITTEN_PROFILE_REPLAY="on"),
                        dict(WRITTEN_PROFILE_OPENAI_API_KEY="sk-admin-fixture"),
                        dict(WRITTEN_PROFILE_OPENAI_PROJECT=""),dict(WRITTEN_STUDENT_SOL="other"),
                        dict(WRITTEN_STUDENT_CLAIM_REFS="1"),
                        dict(WRITTEN_STUDENT_CLAIM_REFS="unknown", WRITTEN_PROFILE_STUDENT_SCHEMA="student_private"),
                        dict(WRITTEN_STUDENT_LUNA_WORKERS="4"),
                        dict(WRITTEN_STUDENT_LUNA_WORKERS="5", WRITTEN_PROFILE_STUDENT_SCHEMA="student_private")):
            with patch.dict(os.environ,invalid), self.assertRaises(ValueError):
                self.run_once()
        self.data["sol_policy"] = "wrong"
        with self.assertRaises(ValueError):
            self.run_once()
        self.send.assert_not_called()
        self.store.sol_reserve.assert_not_called()

    def test_exhaustion_and_mixed_history_fail_before_egress(self):
        self.data["sol_spent"] = runtime.engine.CAP
        with self.assertRaises(ValueError):
            self.run_once()
        self.data.update(sol_spent=0,sol_history=[dict(owner=str(uuid4()),record={})])
        with self.assertRaises(ValueError):
            self.run_once()
        self.send.assert_not_called()

    def test_wait_for_terminal_path_without_new_inference(self):
        self.store.sol_joint.side_effect = [{"state":"waiting"},{"state":"complete","path":["skip"]}]
        guard = Mock(return_value=True)
        session = runtime.Session(self.store,uuid4(),self.data,guard,active=lambda:True)
        with patch.object(runtime,"sleep"):
            self.assertEqual(session.answer({"root":1},{}),["skip"])
        self.assertIsNone(self.store.sol_joint.call_args.args[1])
        self.send.assert_not_called()
