"""Synthetic Responses stream fixtures. No account, stored credential, or network."""
from io import BytesIO
import json
import os
from unittest import TestCase
from unittest.mock import Mock, patch

import anchor_reader as reader


SCHEMA = dict(type="object", properties={"label": dict(type="string")},
              required=["label"], additionalProperties=False)
PIECES = ('{"label":', '"雪', 'だるま"}')
USAGE = dict(input_tokens=91, cached_input_tokens=5, output_tokens=40, reasoning_tokens=17)
COUNTS = dict(input_tokens=91, output_tokens=40, output_tokens_details=dict(reasoning_tokens=17),
              input_tokens_details=dict(cached_tokens=5))


def event(kind, **fields):
    payload = json.dumps(dict(type=kind, **fields), ensure_ascii=False).encode()
    return b"event: " + kind.encode() + b"\r\ndata: " + payload + b"\r\n\r\n"


def terminal(status="completed", *, value="".join(PIECES), **fields):
    message = dict(type="message", role="assistant", status="completed", id="msg",
                   content=[dict(type="output_text", text=value)])
    response = dict(model=reader.SOL, status=status, id="resp", store=False, usage=COUNTS,
                    output=[dict(type="reasoning"), message])
    return event("response." + status, response=response | fields)


def pieces(parts=PIECES):
    return b"".join(event("response.output_text.delta", delta=v, item_id="msg", output_index=1,
                          content_index=0, sequence_number=i) for i, v in enumerate(parts, 1))


class StreamReader(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, clear=True))
        self.connect = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.cli = self.enterContext(patch.object(reader.sol, "_run_codex", side_effect=AssertionError))
        self.saved = self.enterContext(patch("profile_project.saved_binding", return_value=("proj_test", "dummy")))
        self.https = self.enterContext(patch.object(reader, "HTTPSConnection"))
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.getheader.return_value = "text/event-stream; charset=utf-8"
        self.reserve = Mock(return_value=True)
        self.piece = Mock()
        self.report = Mock()

    def tearDown(self):
        self.connect.assert_not_called()
        self.cli.assert_not_called()

    def api(self, wire, **changes):
        self.response.readline.side_effect = BytesIO(wire).readline
        options = dict(model=reader.SOL, transport="api", saved_project=True, reserve=self.reserve,
                       stream_piece=self.piece, stream_status=self.report)
        return reader.call("synthetic prompt", SCHEMA, **(options | changes))

    def test_incremental_text_only_and_exact_request(self):
        seen = []
        self.piece.side_effect = seen.append
        self.reserve.side_effect = lambda **kw: self.https.call_count == 0
        def reported(status, usage):
            self.assertEqual(status, "completed")
            self.assertEqual(seen, list(PIECES))
            self.assertEqual(usage, USAGE)
            usage.clear()
        self.report.side_effect = reported
        wire = (b": heartbeat\r\n\r\ndata: {\"type\":\"response.created\",\n"
                b'data: "response":{"id":"resp","store":false}}\n\n'
                + event("response.reasoning_summary_text.delta", delta="not a text part")
                + event("response.output_item.added", output_index=1,
                        item=dict(type="message", role="assistant", id="msg"))
                + event("response.content_part.added", part=dict(type="output_text"),
                        content_index=0, output_index=1, item_id="msg")
                + pieces() + event("response.output_text.done", item_id="msg", output_index=1, content_index=0,
                                   text="".join(PIECES)) + terminal())
        self.assertEqual(self.api(wire), (dict(label="雪だるま"), USAGE))
        self.assertEqual(seen, list(PIECES))
        self.report.assert_called_once()
        self.saved.assert_called_once()
        self.https.assert_called_once_with("us.api.openai.com", timeout=720)
        self.conn.request.assert_called_once()
        args, kwargs = self.conn.request.call_args
        self.assertEqual(args, ("POST", "/v1/responses"))
        self.assertEqual(kwargs["headers"]["OpenAI-Project"], "proj_test")
        self.assertEqual(kwargs["headers"]["Accept"], "text/event-stream")
        body = kwargs["body"]
        self.assertEqual(body, reader._request(reader.SOL, "synthetic prompt", SCHEMA, (), 16000, stream=True))
        self.assertEqual(json.loads(body), json.loads(
            reader._request(reader.SOL, "synthetic prompt", SCHEMA, (), 16000)) | {"stream": True})
        self.reserve.assert_called_once_with(model=reader.SOL, image_count=0,
                                            body_bytes=len(body), max_output_tokens=16000)
        self.response.read.assert_not_called()
        self.conn.close.assert_called_once()

    def test_text_arrives_before_terminal_event(self):
        def before_next(piece):
            if piece == PIECES[0]:
                self.assertEqual(self.response.readline.call_count, 3)
                self.report.assert_not_called()
        self.piece.side_effect = before_next
        counts = dict(input_tokens=1, output_tokens=1)
        _, usage = self.api(pieces() + terminal(usage=counts))
        self.assertEqual(usage, counts | {"cached_input_tokens": 0})

    def test_no_credentials_or_submission_on_bad_route_or_callback(self):
        for opts in [dict(transport="cli", saved_project=False), dict(model=reader.LUNA),
                     dict(stream_piece=True), dict(stream_piece=None), dict(stream_status=3)]:
            with self.subTest(opts=opts), self.assertRaises(reader.ReaderError):
                self.api(b"", **opts)
        self.saved.assert_not_called()
        self.reserve.assert_not_called()
        self.reserve.return_value = False
        with self.assertRaisesRegex(reader.ReaderError, "^unreserved$"):
            self.api(b"")
        self.https.assert_not_called()
        self.report.assert_not_called()

    def test_consumer_failure_drains_once_and_preserves_billable_counts(self):
        self.piece.side_effect = reader.ReaderError("private payload")
        with self.assertRaisesRegex(reader.ReaderError, "^stream-callback-failed$") as failure:
            self.api(pieces() + terminal())
        self.piece.assert_called_once_with(PIECES[0])
        self.report.assert_called_once_with("completed", USAGE)
        self.assertEqual(failure.exception.stream_status, "completed")
        self.assertEqual(failure.exception.usage, USAGE)
        self.reserve.assert_called_once()
        self.conn.request.assert_called_once()

    def test_status_handler_failure_cannot_hide_counts_or_leak_text(self):
        self.report.side_effect = ValueError("private payload")
        with self.assertRaisesRegex(reader.ReaderError, "^stream-status-failed$") as failure:
            self.api(pieces() + terminal())
        self.assertEqual(failure.exception.usage, USAGE)
        self.conn.request.assert_called_once()

    def test_unfinished_response_reports_counts_only(self):
        for status in ("incomplete", "failed", "cancelled"):
            with self.subTest(status=status), self.assertRaisesRegex(reader.ReaderError, "^incomplete-stream$"):
                self.api(pieces(PIECES[:1]) + terminal(status, error={"message": "private details"}))
            self.report.assert_called_once_with(status, USAGE)
            self.report.reset_mock()
            self.conn.request.assert_called_once()
            self.conn.request.reset_mock()

    def test_broken_stream_keeps_reservation_and_never_falls_back(self):
        for wire in [pieces(), b"data: [DONE]\n\n", b"data: {}\n\n", b"data: \xff\n\n",
                     b'data: {"type":"error","type":"response.completed"}\n\n',
                     event("error", message="private payload"), b"event: wrong\n" + pieces()[33:]]:
            with self.subTest(wire=wire), self.assertRaises(reader.ReaderError) as failure:
                self.api(wire)
            self.assertNotIn("private payload", str(failure.exception))
            self.assertEqual(failure.exception.usage, {})
            self.report.assert_called_once_with("uncertain", {})
            self.report.reset_mock()
            self.conn.request.assert_called_once()
            self.conn.request.reset_mock()

    def test_foreign_id_never_attributes_usage(self):
        start = event("response.created", response=dict(id="resp"))
        for bad in [event("response.output_text.delta", response_id="foreign", delta="private"),
                    terminal(id="foreign")]:
            with self.assertRaisesRegex(reader.ReaderError, "^invalid-stream$"):
                self.api(start + bad + terminal())
            self.report.assert_called_once_with("uncertain", {})
            self.report.reset_mock()
        self.piece.assert_not_called()

    def test_invalid_or_mixed_identity_suppresses_callbacks(self):
        fields = dict(item_id="msg", output_index=1, content_index=0)
        for change in [dict(item_id=""), dict(item_id=None), dict(output_index=-1), dict(output_index=False),
                       dict(content_index=False), dict(content_index=None), dict(output_index=1.0)]:
            wire = event("response.output_text.delta", delta="private", **(fields | change))
            with self.subTest(change=change), self.assertRaises(reader.ReaderError):
                self.api(wire + pieces() + terminal())
        for added in [event("response.output_item.added", output_index=1,
                            item=dict(id="other", role="assistant", type="message")),
                      event("response.content_part.added", part=dict(type="refusal"), **fields)]:
            with self.assertRaises(reader.ReaderError):
                self.api(added + pieces() + terminal())
        self.piece.assert_not_called()

    def test_cannot_accept_different_text_item_or_invalid_completion(self):
        delta = "response.output_text.delta"
        for wire in [
            terminal(), pieces() + terminal(value='{"label":"other"}'),
            pieces() + terminal(store=True), pieces() + terminal(model=reader.LUNA),
            pieces() + terminal(error="private"), pieces() + terminal(output=[]),
            pieces() + terminal(incomplete_details={"reason": "limit"}),
            event(delta, delta="".join(PIECES), item_id="other") + terminal(),
            event(delta, delta="".join(PIECES), output_index=0) + terminal(),
            event(delta, delta="".join(PIECES), content_index=1) + terminal(),
            event(delta, delta=PIECES[0], item_id="first")
                + event(delta, delta="".join(PIECES[1:]), item_id="second") + terminal(),
            event("response.refusal.delta", delta="private") + pieces() + terminal(),
            pieces() + event(delta, delta="", sequence_number=2) + terminal(),
            pieces() + event("response.output_text.done", text="different") + terminal(),
        ]:
            with self.subTest(wire=wire), self.assertRaises(reader.ReaderError) as failure:
                self.api(wire)
            self.assertEqual(failure.exception.usage, USAGE)
            self.report.assert_called_once_with("completed", USAGE)
            self.report.reset_mock()

    def test_strict_schema_after_partial_callback(self):
        for invalid in ['{"label":false}', '{"label":"a","label":"b"}', "not JSON"]:
            with self.subTest(invalid=invalid), self.assertRaises(reader.ReaderError) as failure:
                self.api(pieces([invalid]) + terminal(value=invalid), stream_status=None)
            self.assertEqual(failure.exception.usage, USAGE)

    def test_usage_validation_and_limit(self):
        for counts in [None, {}, COUNTS | dict(input_tokens=True), COUNTS | dict(output_tokens=-1),
                       COUNTS | dict(output_tokens_details={"reasoning_tokens": 41}),
                       COUNTS | dict(input_tokens_details={"cached_tokens": 92})]:
            with self.subTest(counts=counts), self.assertRaisesRegex(reader.ReaderError, "^invalid-usage$"):
                self.api(pieces() + terminal(usage=counts))
            self.report.assert_called_once_with("completed", {})
            self.report.reset_mock()
        with self.assertRaisesRegex(reader.ReaderError, "^invalid-usage$"):
            self.api(pieces() + terminal(), max_output_tokens=20)
        self.report.assert_called_once_with("completed", USAGE)

    def test_no_redirect_json_fallback_or_unbounded_read(self):
        for status, mime in [(307, "text/event-stream"), (429, "text/event-stream"),
                             (500, "text/event-stream"), (200, "application/json")]:
            self.response.status = status
            self.response.getheader.return_value = mime
            with self.assertRaises(reader.ReaderError):
                self.api(pieces() + terminal())
            self.response.readline.assert_not_called()
            self.conn.request.assert_called_once()
            self.conn.request.reset_mock()
        self.response.getheader.return_value = "text/event-stream"
        for limit in ("_MAX_STREAM", "_MAX_RESULT"):
            with patch.object(reader, limit, 12), self.assertRaisesRegex(reader.ReaderError, "^stream-limit$"):
                self.api(pieces() + terminal())
        self.piece.assert_not_called()
