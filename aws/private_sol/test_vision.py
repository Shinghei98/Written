"""Offline operator tests with temporary JPEG swatches and mocked transport."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock, patch

from PIL import Image

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root / folder) for folder in (
    "aws/private_sol", ".", "tools", "semantic/src", "aws/campus", "aws/campus/inference",
    "aws/campus/profile", "aws/experiments/nova",
)]

import vision
from prepare_internal_recall import ACTIONS


class VisionTests(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError))
        self.enterContext(patch.object(vision.anchor_reader, "HTTPSConnection", side_effect=AssertionError))
        fake = {"WRITTEN_PROFILE_OPENAI_API_KEY": "offline"}
        self.enterContext(patch.object(vision.anchor_reader, "os", SimpleNamespace(environ=fake, getenv=fake.get)))
        self.transport = self.enterContext(patch.object(vision.anchor_reader, "_submit", side_effect=self.response))
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.owner = "synthetic-owner"
        self.first, self.second = self.batch("first"), self.batch("second")
        self.authorize = Mock(return_value=True)
        self.permit = Mock(return_value=True)
        self.reserve = Mock(return_value=True)
        self.record = Mock(return_value=True)
        self.send = vision.Submission(False, 30, 1024, self.reserve, self.record)
        self.note = "A blue fabric swatch"

    def batch(self, name):
        path = self.folder / f"private-{name}.jpg"
        Image.new("RGB", (16, 16), "blue").save(path)
        card = dict(id=name, source="photos", action=ACTIONS["captured"], photo=True, context="",
                    date=None, event="local-event-" + name, image_sha256=sha256(path.read_bytes()).hexdigest())
        scan = dict(kind="captured", ocr=["approved line"], metadata=dict(city="private-location"))
        return vision.Batch([card], {name: scan}, {name: path}, "submit", None)

    def response(self, body, *args):
        packet = json.loads(body)
        self.assertEqual(packet["model"], vision.anchor_reader.LUNA)
        self.assertIs(packet["store"], False)
        self.assertEqual(len(packet["input"][0]["content"]), 2)
        part = dict(type="output_text", text=json.dumps({"o": [[1, self.note]]}))
        return dict(model=packet["model"], status="completed", store=False,
                    output=[dict(type="message", role="assistant", status="completed", content=[part])],
                    usage=dict(input_tokens=20, output_tokens=10))

    def run_batches(self, items, submission, **changes):
        opts = dict(owner=self.owner, secret=b"x" * 32, authorize=self.authorize,
                    permit=self.permit, submission=submission)
        return vision.ingest(items, **(opts | changes))

    def replay(self, batch):
        return replace(batch, mode="replay", receipt=deepcopy(self.record.call_args.args[2]))

    def test_generated_probe_uses_one_api_request_and_verified_replay(self):
        saved = Mock(return_value=("offline-project", "offline"))
        with patch.dict(sys.modules, {"profile_project": SimpleNamespace(saved_binding=saved)}):
            result = vision.synthetic_swatch(saved_project=True)
        saved.assert_called_once()
        self.assertEqual(result["requests"], 1)
        self.assertTrue(result["verified"])
        self.assertEqual(result["screened"], 1)
        self.assertNotIn(self.note, json.dumps(result))
        self.transport.assert_called_once()

    def test_fresh_and_offline_replay_have_identical_screened_cards(self):
        result = self.run_batches([self.first], self.send)
        self.transport.assert_called_once()
        body = self.transport.call_args.args[0]
        self.assertIn(b"approved line", body)
        for private in (b"private-location", b"private-first.jpg", b"local-event-first", b"synthetic-owner"):
            self.assertNotIn(private, body)
        self.assertIn(self.note, result[0]["context"])
        self.assertEqual(set(result[0]), {"source", "id", "date", "event", "action", "context"})
        self.assertNotIn("approved line", json.dumps(result))
        stamp = self.first.binding(self.owner)
        self.record.assert_called_once()
        self.assertEqual(self.record.call_args.args[:2], (self.owner, stamp))
        self.assertEqual(self.reserve.call_args.args, (self.owner, stamp))
        self.assertEqual(self.reserve.call_args.kwargs["image_count"], 1)
        self.assertEqual(self.run_batches([self.replay(self.first)], None), result)
        self.authorize.assert_any_call(self.owner, stamp, "submit")
        self.authorize.assert_any_call(self.owner, stamp, "replay")
        self.transport.assert_called_once()
        self.record.assert_called_once()

    def test_mixed_batches_screen_together_in_input_order(self):
        self.run_batches([self.first], self.send)
        old = self.replay(self.first)
        result = self.run_batches([self.second, old], self.send)
        self.assertEqual([row["id"] for row in result], ["second", "first"])
        self.assertEqual(result[0]["event"], result[1]["event"])
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(self.record.call_count, 2)

    def test_parallel_mixed_batches_match_serial_rows_after_reversed_receipts(self):
        self.run_batches([self.first], self.send)
        third = self.batch("third")
        plans = [self.second, self.replay(self.first), third]
        serial = self.run_batches(plans, self.send)
        third_done, order = Event(), []
        def reserve(owner, binding, **counts):
            if binding == self.second.binding(owner):
                return third_done.wait(10)
            return True
        def record(owner, binding, *args):
            order.append(binding)
            if binding == third.binding(owner):
                third_done.set()
            return True
        window = vision.Parallel(4, lambda: True, Mock())
        parallel = replace(self.send, reserve=reserve, record=record, parallel=window)
        self.assertEqual(self.run_batches(plans, parallel), serial)
        self.assertEqual(order, [third.binding(self.owner), self.second.binding(self.owner)])
        self.assertEqual(self.transport.call_count, 5)
        window.abort.assert_not_called()

    def test_two_frames_one_authorized_request_and_slot_order(self):
        batch = vision.Batch(self.first.cards + self.second.cards, self.first.scans | self.second.scans,
                             self.first.paths | self.second.paths, "submit", None)
        def respond(body, *args):
            self.assertEqual(len(json.loads(body)["input"][0]["content"]), 3)
            text = json.dumps({"o": [[2, "A loom"], [1, "A vase"]]})
            part = dict(type="output_text", text=text)
            return dict(model=vision.anchor_reader.LUNA, status="completed", store=False,
                        output=[dict(type="message", role="assistant", status="completed", content=[part])],
                        usage=dict(input_tokens=24, output_tokens=12))
        self.transport.side_effect = respond
        rows = self.run_batches([batch], self.send)
        self.assertEqual(self.reserve.call_args.kwargs["image_count"], 2)
        self.assertEqual([r["id"] for r in rows], ["first", "second"])
        self.assertIn("A vase", rows[0]["context"])
        self.assertIn("A loom", rows[1]["context"])
        self.transport.assert_called_once()

    def test_pixel_replacement_after_approval_is_rejected_before_transport(self):
        Image.new("RGB", (16, 16), "red").save(self.first.paths["first"])
        with self.assertRaisesRegex(vision.anchor_vision.sol.AnalysisError, "changed-image"):
            self.run_batches([self.first], self.send)
        self.transport.assert_not_called()
        self.reserve.assert_not_called()

    def test_uncertain_response_keeps_reservation_without_retrying(self):
        self.transport.side_effect = TimeoutError
        with self.assertRaises(vision.anchor_reader.ReaderError):
            self.run_batches([self.first, self.second], self.send)
        self.reserve.assert_called_once()
        self.transport.assert_called_once()
        self.record.assert_not_called()

    def test_bad_replay_never_spends_on_a_new_batch(self):
        self.run_batches([self.first], self.send)
        saved = self.replay(self.first)
        broken = deepcopy(saved)
        broken.receipt["response"]["observations"][0]["observation"] = "edited"
        altered = deepcopy(saved)
        altered.scans["first"]["ocr"] = ["changed"]
        for old in (broken, altered, replace(saved, receipt={}), replace(saved, mode="submit")):
            for window in (None, vision.Parallel(4, lambda: True, Mock())):
                with self.assertRaises(ValueError):
                    self.run_batches([self.second, old], replace(self.send, parallel=window))
        for options in (dict(owner="another-owner"), dict(secret=b"y" * 32)):
            with self.assertRaises(ValueError):
                self.run_batches([saved], None, **options)
        self.transport.assert_called_once()
        self.record.assert_called_once()

    def test_no_implicit_sends_and_no_duplicate_ids(self):
        for items, request in (([], None), ([self.first], None), ([self.first, self.first], self.send),
                               ([replace(self.first, mode="replay")], None),
                               ([replace(self.first, mode="other")], self.send)):
            with self.assertRaises(ValueError):
                self.run_batches(items, request)
        self.transport.assert_not_called()

    def test_approval_and_reservation_are_required_for_each_batch(self):
        self.authorize.side_effect = lambda who, key, op: key == self.first.binding(self.owner)
        with self.assertRaises(ValueError):
            self.run_batches([self.first, self.second], self.send)
        self.authorize.side_effect = None
        self.reserve.return_value = False
        with self.assertRaises(vision.anchor_reader.ReaderError):
            self.run_batches([self.first], self.send)
        self.transport.assert_not_called()
        self.record.assert_not_called()

    def test_withdrawal_after_reservation_prevents_submission(self):
        def revoke(*args, **kwargs):
            self.authorize.return_value = False
            return True
        self.reserve.side_effect = revoke
        with self.assertRaises(vision.anchor_reader.ReaderError):
            self.run_batches([self.first], self.send)
        self.transport.assert_not_called()

    def test_record_failure_stops_processing_without_retry(self):
        self.record.return_value = False
        with self.assertRaises(ValueError):
            self.run_batches([self.first, self.second], self.send)
        self.transport.assert_called_once()
        self.record.assert_called_once()

    def test_unresolved_or_unpermitted_observations_do_not_leave_screening(self):
        self.permit.return_value = False
        self.assertEqual(self.run_batches([self.first], self.send), [])
        self.permit.return_value = True
        self.note = "unresolved"
        self.assertEqual(self.run_batches([self.second], self.send), [])

    def test_withdrawal_during_screening_cancels_entire_export(self):
        def revoke(*args):
            self.authorize.return_value = False
            return True
        self.permit.side_effect = revoke
        with self.assertRaises(ValueError):
            self.run_batches([self.first], self.send)
        self.transport.assert_called_once()


if __name__ == "__main__":
    main()
