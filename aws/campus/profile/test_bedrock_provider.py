"""No credentials, network or CLI. Exercise real wire schemas and the streaming transport."""
import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image

import bedrock_provider as br
import direct_claims
import origin_match
import run_sol_analysis as sol
import smoke
import sol_wire


def answer(payload, **extra):
    part = dict(type="output_text", text=json.dumps(payload))
    message = dict(type="message", role="assistant", content=[part])
    return dict(status="completed", output=[dict(type="reasoning"), message], **extra)


def complete(payload):
    return (b": heartbeat\r\n\r\nevent: response.output_text.delta\n"
            b'data: {"type":"response.output_text.delta","delta":"not a result"}\n\n'
            b"event: response.completed\r\ndata: " +
            json.dumps(dict(type="response.completed", response=payload)).encode() + b"\r\n\r\n")


def fusion(provider, rows="[]", **kwargs):
    return provider("Global" + sol_wire.MARKER + rows, direct_claims.schema(), (),
                    model=sol.MODEL, **kwargs)


class Reader(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("unexpected socket")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")))
        self.roles = self.enterContext(patch.object(smoke, "task_credentials"))
        self.send = Mock(side_effect=smoke.offline)
        self.verify = Mock(return_value=True)
        self.provider = br.BedrockProvider(self.verify, send=self.send)

    def test_large_sol_packet_is_not_truncated_and_answers_expand(self):
        rows = json.dumps(dict(evidence=[[n, "books", "read", "2026-03-01", "島", n] for n in range(25000)]))
        result = fusion(self.provider, rows)
        self.assertEqual(result["findings"][0]["target"], "activity")
        body, = self.send.call_args.args
        self.assertGreater(len(body), 1_000_000)
        data = json.loads(body)
        self.assertEqual(data["model"], "openai.gpt-6.2-sol")
        self.assertEqual(data["max_output_tokens"], 32000)
        self.assertEqual(data["reasoning"], {"effort": "high"})
        self.assertIs(data["stream"], True)
        self.assertIs(data["store"], False)
        self.assertNotIn("tools", data)
        self.assertIs(data["text"]["format"]["strict"], True)
        expected = sol_wire.prepare("Global" + sol_wire.MARKER + rows, direct_claims.schema())
        self.assertEqual(expected.schema, data["text"]["format"]["schema"])
        self.assertEqual(expected.prompt, data["input"][0]["content"][0]["text"])
        self.verify.assert_called_once_with()
        self.roles.assert_not_called()

    def test_real_photo_batch_and_exact_digests(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        paths = [root / f"photo-{i}.jpg" for i in range(25)]
        for i, path in enumerate(paths):
            Image.new("RGB", (20, 20), (10*i, 0, 0)).save(path)
        hashes = [sha256(p.read_bytes()).hexdigest() for p in paths]
        prompt = "Vision" + sol_wire.MARKER + "[]"
        rows = [[i+1, f"Red square {i}"] for i in range(25)]
        self.send.side_effect = lambda _: answer(dict(o=rows))
        result = self.provider(prompt, sol.VISION, paths, model="gpt-6-luna", image_hashes=hashes)
        self.assertEqual(result["observations"][-1], dict(id=25, observation="Red square 24"))
        body, = self.send.call_args.args
        data = json.loads(body)
        self.assertEqual(data["model"], "openai.gpt-6-luna")
        self.assertEqual(data["max_output_tokens"], 4000)
        self.assertEqual(data["reasoning"], {"effort": "low"})
        self.assertNotIn("photo-0.jpg", str(data))
        images = data["input"][0]["content"][1:]
        self.assertEqual(len(images), len(paths))
        for image, original in zip(images, paths):
            self.assertEqual(base64.b64decode(image["image_url"].split(",")[1]), original.read_bytes())
        paths[0].write_bytes(paths[-1].read_bytes())
        for batch, digests in [(paths, hashes), (paths, ()), (paths*2, hashes*2)]:
            with self.assertRaises(br.BedrockError):
                self.provider(prompt, sol.VISION, batch, model="gpt-6-luna", image_hashes=digests)
        self.assertEqual(self.send.call_count, 1)

    def test_origin_is_separate_and_strict(self):
        city = dict(city="Chicago", country="US", citations=[1])
        self.send.side_effect = [answer(city), answer({**city, "citations": ["USER"]})]
        prompt = "Blind city request"
        result = self.provider(prompt, origin_match._SCHEMA, (), model=sol.MODEL, timeout=45)
        self.assertEqual(result, city)
        data = json.loads(self.send.call_args.args[0])
        self.assertEqual(data["max_output_tokens"], 2000)
        self.assertEqual(data["input"][0]["content"], [dict(type="input_text", text=prompt)])
        with self.assertRaises(br.BedrockError):
            self.provider(prompt, origin_match._SCHEMA, (), model=sol.MODEL, timeout=45)

    def test_no_call_for_invalid_model_changed_authorization_or_oversize(self):
        for model in ("gpt-6-luna", "unknown"):
            with self.assertRaises(br.BedrockError):
                self.provider("input", direct_claims.schema(), (), model=model)
        with patch.object(br, "_MAX_BODY", 100), self.assertRaises(br.BedrockError):
            fusion(self.provider)
        self.verify.return_value = False
        with self.assertRaisesRegex(br.BedrockError, "superseded"):
            fusion(self.provider)
        self.verify.side_effect = PermissionError("expired")
        with self.assertRaises(PermissionError):
            fusion(self.provider)
        self.send.assert_not_called()
        self.assertEqual(self.provider.metrics(), {})

    def test_only_provider_counters_are_aggregated_across_concurrent_calls(self):
        report = dict(input_tokens=7, input_tokens_details=dict(cached_tokens=1), output_tokens=3, private="X")
        self.send.side_effect = lambda _: answer({"terms":[]}, usage=report)
        usage = [{} for _ in range(20)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda record: fusion(self.provider, usage=record), usage))
        for record in usage:
            self.assertEqual(record, dict(input_tokens=7, output_tokens=3, cached_input_tokens=1))
        self.assertEqual(self.provider.metrics(), {"fusion": dict(attempts=20, input_tokens=140,
                                                                  output_tokens=60, cached_input_tokens=20)})
        self.assertEqual(self.verify.call_count, 20)

    def test_reject_incomplete_messages_and_duplicate_keys_without_replaying(self):
        ok = answer({"terms":[]})
        duplicate = answer({})
        duplicate["output"][1]["content"][0]["text"] = '{"terms":[],"terms":[]}'
        cases = [duplicate, dict(ok, store=True), dict(ok, status="incomplete"), dict(ok, output=ok["output"]*2),
                 dict(ok, error={"reason":"private"}), dict(ok, output=[dict(type="function_call")]), answer({})]
        self.send.side_effect = cases
        for bad in cases:
            with self.assertRaises(br.BedrockError) as error:
                fusion(self.provider)
            self.assertTrue(error.exception.ambiguous)
            self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.send.call_count, len(cases))

    def _network(self, status=200, data=None):
        auth, request = Mock(), Mock()
        request.AWSRequest.return_value.headers = {"Authorization":"signed fixture"}
        self.enterContext(patch.dict(sys.modules, {"botocore.auth":auth, "botocore.awsrequest":request}))
        https = self.enterContext(patch.object(br, "HTTPSConnection"))
        timer = self.enterContext(patch.object(br, "Timer"))
        response = https.return_value.getresponse.return_value.__enter__.return_value
        response.status = status
        self.uid = str(uuid4())
        headers = {"Content-Type":"text/event-stream; charset=UTF-8", "Retry-After":"2",
                   "x-amzn-requestid":"UNTRUSTED-HEADER", "x-request-id":self.uid}
        response.getheader.side_effect = headers.get
        if data:
            response.readline.side_effect = BytesIO(data).readline
        self.provider = br.BedrockProvider(self.verify)
        return auth, request, https, timer, response

    def test_signed_stream_uses_current_task_credentials_guarded_before_send(self):
        auth, request, https, timer, response = self._network()
        self.roles.side_effect = ["task1", "task2"]
        order = []
        self.verify.side_effect = lambda: order.append("verified")
        https.return_value.request.side_effect = lambda *a, **kw: order.append("submitted")
        for _ in range(2):
            response.readline.side_effect = BytesIO(complete(answer({"terms":[]}))).readline
            self.assertEqual(fusion(self.provider), {"findings":[]})
        self.assertEqual(order, ["verified", "submitted"]*2)
        self.assertEqual([c.args for c in auth.SigV4Auth.call_args_list],
                         [(role, "bedrock-mantle", "us-east-1") for role in ("task1", "task2")])
        self.assertEqual(request.AWSRequest.call_args.kwargs["url"],
                         "https://bedrock-mantle.us-east-1.api.aws/openai/v1/responses")
        connection = https.return_value
        connection.request.assert_called_with("POST", "/openai/v1/responses",
            body=request.AWSRequest.call_args.kwargs["data"], headers={"Authorization":"signed fixture"})
        self.assertEqual(connection.close.call_count, 2)
        self.assertEqual(timer.return_value.cancel.call_count, 2)
        self.assertTrue(710 < timer.call_args.args[0] <= 720)
        connection.sock.settimeout.assert_called_with(90)
        br._abort(connection.sock)
        connection.sock.shutdown.assert_called_once()

    def test_rejected_and_uncertain_calls_never_retry_or_return_provider_text(self):
        _, _, https, _, response = self._network()
        for n, status in enumerate((401, 403, 429, 307, 503), 1):
            response.status = status
            with self.assertRaises(br.BedrockError) as error:
                fusion(self.provider)
            self.assertEqual(error.exception.status, status)
            self.assertEqual(error.exception.ambiguous, status in (307, 503))
            self.assertEqual(error.exception.request_id, self.uid)
            self.assertEqual(error.exception.retry_after, 2)
            self.assertEqual(https.return_value.request.call_count, n)
        response.readline.assert_not_called()

    def test_runtime_us_signing_and_streaming_for_both_sol_readers(self):
        self.enterContext(patch.object(sol, "MODEL", "gpt-6.1-sol"))
        auth, request, https, _, response = self._network()
        model = "us.openai.gpt-6.1-sol"
        response.readline.side_effect = BytesIO(complete(answer({"terms":[]}, model=model))).readline
        self.assertEqual(fusion(self.provider), {"findings":[]})
        city = dict(city="Chicago", country="US", citations=[1])
        response.readline.side_effect = BytesIO(complete(answer(city, model=model))).readline
        self.assertEqual(self.provider("Blind", origin_match._SCHEMA, (), model=sol.MODEL), city)
        host = "bedrock-runtime.us-east-1.amazonaws.com"
        self.assertEqual([c.args for c in https.call_args_list], [(host,), (host,)])
        self.assertEqual([c.args[1:] for c in auth.SigV4Auth.call_args_list], [("bedrock", "us-east-1")]*2)
        calls = zip(request.AWSRequest.call_args_list, https.return_value.request.call_args_list,
                    (32000, 2000), strict=True)
        for signed, sent, limit in calls:
            self.assertEqual(signed.kwargs["url"], "https://" + host + "/openai/v1/responses")
            self.assertEqual(signed.kwargs["headers"]["Host"], host)
            self.assertEqual(signed.kwargs["headers"]["Accept"], "text/event-stream")
            self.assertEqual(sent.args, ("POST", "/openai/v1/responses"))
            self.assertEqual(sent.kwargs["body"], signed.kwargs["data"])
            data = json.loads(sent.kwargs["body"])
            self.assertEqual(data["model"], model)
            self.assertIs(data["stream"], True)
            self.assertIs(data["store"], False)
            self.assertIs(data["text"]["format"]["strict"], True)
            self.assertEqual(data["reasoning"], {"effort":"high"})
            self.assertEqual(data["max_output_tokens"], limit)

    def test_runtime_luna_uses_bounded_nonstreaming_schema_and_no_retry(self):
        self.enterContext(patch.object(sol, "MODEL", "gpt-6.1-sol"))
        auth, request, https, _, response = self._network()
        model = "us.openai.gpt-6-luna"
        response.getheader.side_effect = {"Content-Type": "application/json; charset=UTF-8"}.get
        response.read.return_value = json.dumps(answer({"o":[[1,"blue"]]}, model=model)).encode()
        path = Path(self.enterContext(TemporaryDirectory())) / "test.jpg"
        Image.new("RGB", (64, 64), "blue").save(path)
        def vision():
            return self.provider("Vision" + sol_wire.MARKER + "[]", sol.VISION, [path], model="gpt-6-luna",
                                 image_hashes=[sha256(path.read_bytes()).hexdigest()])
        self.assertEqual(vision(), {"observations":[{"id":1,"observation":"blue"}]})
        signed = request.AWSRequest.call_args.kwargs
        self.assertEqual(signed["url"], "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1/responses")
        self.assertEqual(signed["headers"]["Accept"], "application/json")
        self.assertEqual(auth.SigV4Auth.call_args.args[1:], ("bedrock", "us-east-1"))
        data = json.loads(signed["data"])
        self.assertEqual(data["model"], model)
        self.assertEqual(data["max_output_tokens"], 4000)
        self.assertIs(data["stream"], False)
        self.assertIs(data["store"], False)
        self.assertIs(data["text"]["format"]["strict"], True)
        response.read.assert_called_once_with(br._MAX_EVENT + 1)
        response.read.return_value = b" "*(br._MAX_EVENT+1)
        with self.assertRaises(br.BedrockError) as error:
            vision()
        self.assertTrue(error.exception.ambiguous)
        response.readline.assert_not_called()
        self.assertEqual(https.return_value.request.call_count, 2)

    def test_no_cross_route_fallback_or_mislabeled_models(self):
        with patch.object(sol, "MODEL", "gpt-6.1-sol"):
            with self.assertRaisesRegex(br.BedrockError, "changed-route"):
                fusion(self.provider)
            provider = br.BedrockProvider(self.verify, send=self.send)
            for label in ("gpt-6.2-sol", "us.openai.gpt-6.1-sol", "gpt-6-luna", "other"):
                with self.assertRaisesRegex(br.BedrockError, "invalid-reader"):
                    provider(sol_wire.MARKER+"[]", direct_claims.schema(), (), model=label)
            self.send.assert_not_called()
            self.verify.assert_not_called()
            self.send.side_effect = [answer({"terms":[]}, model=wrong) for wrong in
                                     ("global.openai.gpt-6.1-sol", "openai.gpt-6.2-sol", "other")]
            for _ in range(3):
                with self.assertRaisesRegex(br.BedrockError, "invalid-response"):
                    fusion(provider)
            self.assertEqual(self.send.call_count, 3)
        with patch.object(sol, "MODEL", "unknown"):
            with self.assertRaisesRegex(br.BedrockError, "unsupported-route"):
                fusion(br.BedrockProvider(self.verify, send=self.send))
        self.assertEqual(self.send.call_count, 3)

    def test_deadline_truncation_failed_and_oversized_streams_are_ambiguous(self):
        _, _, https, _, response = self._network()
        for stream in [b"", b'data: {"type":"response.incomplete"}\n\n', b"data: [DONE]\n\n",
                       b"data: " + b"X"*br._MAX_EVENT, b'data: {"type":"error","text":"private"}\n\n']:
            response.readline.side_effect = BytesIO(stream).readline
            with self.assertRaises(br.BedrockError) as error:
                fusion(self.provider)
            self.assertTrue(error.exception.ambiguous)
            self.assertNotIn("private", str(error.exception))
        response.readline.side_effect = TimeoutError("private")
        with self.assertRaisesRegex(br.BedrockError, "timeout"):
            fusion(self.provider)
        self.assertEqual(https.return_value.request.call_count, 6)

    def test_preflight_and_revocation_prevent_live_submission(self):
        _, _, https, _, _ = self._network()
        self.roles.side_effect = RuntimeError("private")
        with self.assertRaisesRegex(br.BedrockError, "preflight") as error:
            fusion(self.provider)
        self.assertFalse(error.exception.ambiguous)
        self.roles.side_effect = None
        self.verify.return_value = False
        with self.assertRaisesRegex(br.BedrockError, "superseded"):
            fusion(self.provider)
        https.return_value.request.assert_not_called()
        self.assertEqual(https.return_value.close.call_count, 2)
