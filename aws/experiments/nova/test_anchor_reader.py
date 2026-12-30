"""Synthetic CLI and US Responses contracts. No account, corpus, or network."""
import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import anchor_reader as reader

SCHEMA = dict(type="object", properties={"ask": dict(type="boolean")},
              required=["ask"], additionalProperties=False)
PROMPT = "Synthetic private prompt"
COUNTS = dict(input_tokens=25, cached_input_tokens=3, output_tokens=8)


def reply():
    return dict(model=reader.LUNA, status="completed", store=False,
                output=[dict(type="reasoning"), dict(type="message", role="assistant", status="completed",
                    content=[dict(type="output_text", text='{"ask":true}')])],
                usage=dict(input_tokens=25, input_tokens_details=dict(cached_tokens=3), output_tokens=8))


class AnchorReader(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"WRITTEN_PROFILE_OPENAI_API_KEY": "dummy"}, clear=True))
        self.connect = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.process = self.enterContext(patch("subprocess.Popen", side_effect=AssertionError))
        self.cli = self.enterContext(patch.object(reader.sol, "_run_codex"))
        self.enterContext(patch.object(reader.sol, "MODEL", reader.SOL))
        self.https = self.enterContext(patch.object(reader, "HTTPSConnection"))
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.getheader.return_value = "application/json; charset=utf-8"
        self.response.read.return_value = json.dumps(reply()).encode()
        self.reserve = Mock(return_value=True)

    def tearDown(self):
        self.connect.assert_not_called()
        self.process.assert_not_called()

    def api(self, **options):
        params = dict(model=reader.LUNA, transport="api", reserve=self.reserve)
        return reader.call(PROMPT, SCHEMA, **(params | options))

    def test_signed_in_reader_for_both_roles(self):
        def fake(prompt, schema, paths, *, model, usage, timeout):
            self.assertEqual((prompt, schema, paths, timeout), (PROMPT, SCHEMA, (), 170))
            self.assertEqual(model, expected)
            usage.update(COUNTS)
            return dict(ask=False)

        self.cli.side_effect = fake
        for expected in (reader.SOL, reader.LUNA):
            result = self.api(model=expected, transport="cli", timeout=170)
            self.assertEqual(result, (dict(ask=False), COUNTS))
        self.assertEqual(self.cli.call_count, 2)
        self.reserve.assert_not_called()
        self.https.assert_not_called()

    def test_wrong_route_or_inputs_fail_before_call(self):
        for invalid in (dict(model="Sol"), dict(transport="auto"), dict(max_output_tokens=True),
                        dict(timeout=0), dict(images="x"), dict(images=["/missing-image.jpg"])):
            with self.subTest(invalid=invalid), self.assertRaises(reader.ReaderError):
                self.api(**invalid)
        with patch.object(reader.sol, "MODEL", "another-provider"), self.assertRaises(reader.ReaderError):
            self.api(transport="cli")
        self.reserve.assert_not_called()
        self.https.assert_not_called()
        self.cli.assert_not_called()

    def test_no_credential_substitution_or_spend_without_reservation(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "other"}, clear=True), self.assertRaises(reader.ReaderError):
            self.api()
        self.reserve.assert_not_called()
        for reserve in (None, Mock(return_value=False), Mock(return_value=1), Mock(side_effect=ValueError(PROMPT))):
            with self.assertRaisesRegex(reader.ReaderError, "^unreserved$"):
                self.api(reserve=reserve)
        self.https.assert_not_called()
        self.cli.assert_not_called()

    def test_api_sends_only_user_packet_after_reservation(self):
        def approve(**counts):
            self.https.assert_not_called()
            return True

        self.reserve.side_effect = approve
        with TemporaryDirectory() as folder:
            image = Path(folder) / "private.jpg"
            Image.new("RGB", (8, 8), "blue").save(image, "JPEG")
            jpg = image.read_bytes()
            self.assertEqual(self.api(images=[image], timeout=300), (dict(ask=True), COUNTS))
        self.https.assert_called_once_with("us.api.openai.com", timeout=300)
        self.conn.request.assert_called_once()
        args, kwargs = self.conn.request.call_args
        self.assertEqual(args, ("POST", "/v1/responses"))
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer dummy")
        body = kwargs["body"]
        self.reserve.assert_called_once_with(model=reader.LUNA, body_bytes=len(body), image_count=1,
                                             max_output_tokens=16000)
        self.assertNotIn(b"private.jpg", body)
        self.assertNotIn(b"dummy", body)
        image_url = "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii")
        packet = json.loads(body)
        self.assertEqual(packet, dict(model=reader.LUNA, store=False, stream=False, max_output_tokens=16000,
            reasoning=dict(effort="low"), input=[dict(role="user", content=[
                dict(type="input_text", text=PROMPT), dict(type="input_image", image_url=image_url)])],
            text=dict(format=dict(type="json_schema", strict=True, name="interview", schema=SCHEMA))))
        self.conn.close.assert_called_once()
        self.cli.assert_not_called()

    def test_explicit_saved_binding_selects_only_its_own_project(self):
        with patch("profile_project.saved_binding",return_value=("proj_mock","fake-service")) as read:
            self.api()
            read.assert_not_called()
            self.api(saved_project=True)
            headers = self.conn.request.call_args.kwargs["headers"]
            self.assertEqual(headers["OpenAI-Project"], "proj_mock")
            self.assertEqual(headers["Authorization"], "Bearer fake-service")
            read.side_effect = reader.ReaderError("missing-profile-key")
            with self.assertRaises(reader.ReaderError):
                self.api(saved_project=True)
            self.assertEqual(self.conn.request.call_count, 2)
        self.cli.assert_not_called()

    def test_only_decodable_jpeg_on_either_route(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "private.md"
            for data in (b"plain text", b"\xff\xd8\xffspoof", b"\xff\xd8\xff" + b"." * 4 * 1024**2):
                path.write_bytes(data)
                for transport in ("api", "cli"):
                    with self.subTest(transport=transport, length=len(data)), self.assertRaises(reader.ReaderError):
                        self.api(transport=transport, images=[path])
        self.cli.assert_not_called()
        self.reserve.assert_not_called()
        self.https.assert_not_called()

    def test_invalid_response_never_replayed_or_fallback(self):
        for changes in (dict(model=reader.SOL), dict(status="incomplete"), dict(store=True),
                        dict(error=PROMPT), dict(output=[]), dict(output=reply()["output"] * 2),
                        dict(usage={}), dict(usage=dict(input_tokens=True, output_tokens=2)),
                        dict(usage=dict(input_tokens=40, output_tokens=20000))):
            self.response.read.return_value = json.dumps(reply() | changes).encode()
            with self.subTest(changes=changes), self.assertRaises(reader.ReaderError) as failure:
                self.api()
            self.assertNotIn(PROMPT, str(failure.exception))
            self.conn.request.assert_called_once()
            self.conn.request.reset_mock()
        self.cli.assert_not_called()

    def test_strict_output(self):
        for text in ('{"ask":true,"ask":false}', '{"ask":1}', '{"ask":false,"extra":0}', "[]", "null", PROMPT):
            raw = reply()
            raw["output"][-1]["content"][0]["text"] = text
            self.response.read.return_value = json.dumps(raw).encode()
            with self.subTest(text=text), self.assertRaises(reader.ReaderError):
                self.api()

    def test_no_redirect_diagnostics_or_retry(self):
        for status in (307, 429, 500):
            self.response.status = status
            with self.assertRaises(reader.ReaderError):
                self.api()
            self.response.read.assert_not_called()
            self.conn.request.assert_called_once()
            self.conn.request.reset_mock()
        self.cli.assert_not_called()

    def test_sensitive_errors_are_redacted(self):
        self.cli.side_effect = reader.sol.AnalysisError(PROMPT)
        self.conn.request.side_effect = TimeoutError(PROMPT)
        for transport in ("api", "cli"):
            with self.assertRaisesRegex(reader.ReaderError, "^reader-failed$"):
                self.api(transport=transport)
        self.cli.assert_called_once()
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
