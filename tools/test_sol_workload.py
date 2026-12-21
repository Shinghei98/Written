"""Synthetic timings. No network or model executable."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import json
import subprocess
import sys

from incremental_sol import Session
import direct_claims
import run_sol_analysis as sol
import sol_wire
import sol_workload as trace
from test_direct_pooling import direct
from test_live_card_policy import report


class Workload(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.log = self.root / "sol-workload.jsonl"
        self.enterContext(patch.object(trace, "ENABLED", True))
        self.session = Session(self.root, b"synthetic private key"*2, ontology=sol.DIRECT)
        self.rows = report("PRIVATE subject")["evidence"]
        self.job = direct_claims.investigation(self.rows)

    def events(self):
        self.assertEqual(self.log.stat().st_mode & 0o077, 0)
        text = self.log.read_text()
        self.assertNotIn("PRIVATE", text)
        return [json.loads(row) for row in text.splitlines()]

    def test_cli_timestamps_usage_and_opaque_payload(self):
        # A local echo process mimics CLI JSONL, including data that must never be logged.
        payload = b'\x7b"type":"turn.started"\x7d\n' + (
            b'{"type":"item.completed","item":{"type":"agent_message","text":"PRIVATE"}}\n'
            b'{"type":"turn.completed","usage":{"input_tokens":52,"output_tokens":10,'
            b'"extra":"PRIVATE","cached_input_tokens":-2}}\n')
        with trace.reader(self.root, self.job, 0):
            result = trace.run_cli([sys.executable, "-c", "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"],
                                   input=payload, timeout=5)
        self.assertEqual(result.stdout, payload)
        rows = self.events()
        self.assertEqual([r["step"] for r in rows], ["reader_start","cli_launch","turn.started",
                         "message.completed","turn.completed","cli_exit","reader_done"])
        self.assertEqual(rows[0]["model"], sol.MODEL)
        self.assertEqual(rows[-3]["input_tokens"], 52)
        self.assertNotIn("cached_input_tokens", rows[-3])
        self.assertNotIn("reasoning_output_tokens", rows[-3])

    def test_transport_retry_keeps_valid_siblings_and_signed_cache_once(self):
        raw = dict(findings=[direct("activity", "PRIVATE rowing", 1)[1]])
        packet = sol_wire.encode(self.job, raw)
        packet["f"].append({"s": ["PRIVATE malformed"]})
        calls = []
        with patch.object(sol, "_run_codex", side_effect=[sol.AnalysisError("network"), packet]) as model, \
                patch.object(sol.time, "sleep"):
            for _ in range(2):
                calls.append(self.session.read(trace.queued(self.job), self.root, lambda: None))
        self.assertEqual(model.call_count, 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(calls[0]["rejected"], {"finding-shape": 1})
        key = calls[0]["items"][0]["entry"]["request_sha256"]
        card = {"_trace":{"request_sha256":key}}
        trace.event(SimpleNamespace(cache_root=self.root), "selection_ready", cards=[card])
        rows = self.events()
        self.assertNotIn(key, self.log.read_text())
        phases = [r["step"] for r in rows]
        self.assertEqual({r["task"] for r in rows if r["step"] == "reader_start"}, {"fusion"})
        self.assertEqual(phases.count("slot_acquired"), 1)
        self.assertEqual(phases.count("verify_start"), 2)
        self.assertEqual(phases.count("transport_failed"), 1)
        self.assertEqual(phases.count("response_rejected"), 0)
        self.assertEqual(next(row["findings"] for row in rows if row["step"] == "decoded"), 1)
        self.assertEqual(phases.count("cached_response_validated"), 1)
        self.assertNotIn("feed_returned", phases)
        self.assertEqual(phases.count("reader_done"), 2)
        self.assertLessEqual(rows[0]["queued_ms"], rows[0]["ms"])
        self.assertEqual(rows[-1]["contributors"], {next(r["request"] for r in rows if "request" in r):1})

    def test_observation_timings_log_counts_and_no_text(self):
        for task in ("vision", "observe"):
            job = sol.Job(task, {}, self.rows, sol.VISION)
            with trace.reader(self.root, job, 0):
                trace.findings({"observations": []}, {"observations": {"PRIVATE": "PRIVATE", "b": "unresolved"}})
        rows = self.events()
        self.assertEqual([r["task"] for r in rows if r["step"] == "reader_start"], ["vision", "observe"])
        self.assertEqual({r["model"] for r in rows if r["step"] == "reader_start"}, {sol.observation_model()})
        self.assertEqual([(r["observations"],r["unresolved"]) for r in rows if r["step"] == "decoded"],
                         [(2, 1), (2, 1)])

    def test_unknown_model_and_task_names_are_not_logged(self):
        job = SimpleNamespace(task="PRIVATE", model="PRIVATE", cards=self.rows, images=())
        with trace.reader(self.root, job, 0):
            pass
        start, _ = self.events()
        self.assertEqual((start["task"], start["model"]), ("other", "other"))

    def test_malformed_envelope_never_retried_as_a_transport_error(self):
        with patch.object(sol, "_run_codex", return_value={"PRIVATE": []}) as send:
            with self.assertRaisesRegex(sol.RequestExhausted, "invalid-envelope"):
                self.session.read(self.job, self.root, lambda: None)
            send.assert_called_once()
        self.assertEqual(sum(row["step"] == "response_rejected" for row in self.events()), 1)

    def test_timeout_and_rejected_guard_do_not_leak(self):
        with self.assertRaises(subprocess.TimeoutExpired), trace.reader(self.root, self.job, 0):
            with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("PRIVATE", 1)):
                trace.run_cli(["PRIVATE"], input=b"PRIVATE", timeout=1)
        def deny():
            raise ValueError("PRIVATE")
        with patch.object(sol, "_codex", side_effect=AssertionError("no external calls")):
            with self.assertRaises(ValueError):
                self.session.read(self.job, self.root, deny)
        self.assertEqual([r["step"] for r in self.events()].count("reader_failed"), 2)
        self.assertIsNone(trace._active.get())

    def test_disabled_or_untrusted_destination(self):
        with patch.object(trace, "ENABLED", False), trace.reader(self.root, self.job, 0):
            trace.mark("disabled")
        self.assertFalse(self.log.exists())
        target = self.root / "other"
        target.touch(mode=0o600)
        self.log.symlink_to(target)
        with trace.reader(self.root, self.job, 0):
            trace.mark("test")
        self.assertEqual(target.stat().st_size, 0)
