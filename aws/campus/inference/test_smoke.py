"""Offline AWS staging checks. Run from the repo root with PYTHONPATH=tools."""
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import smoke


class SyntheticInference(TestCase):
    def test_default_is_offline_and_unknown_modes_cannot_call_bedrock(self):
        with (patch.object(smoke, "task_credentials") as creds, patch.object(smoke, "post") as post,
              redirect_stdout(StringIO()) as out):
            self.assertEqual(smoke.main([]), 0)
            self.assertEqual(smoke.main(["offline"]), 0)
            self.assertEqual(smoke.main(["live", "profile.json"]), 2)
            self.assertEqual(smoke.main(["LIVE"]), 2)
            creds.assert_not_called()
            post.assert_not_called()
            self.assertNotIn("profile.json", out.getvalue())

    def test_bounded_live_fixture_has_no_user_data_or_cross_model_image(self):
        calls = []

        def send(creds, raw):
            calls.append(json.loads(raw))
            self.assertLessEqual(len(raw), 8192)
            return smoke.offline(raw)

        with (patch.object(smoke, "post", side_effect=send), patch.object(smoke, "task_credentials"),
              patch.object(smoke, "signal") as timer, redirect_stdout(StringIO()) as out):
            self.assertEqual(smoke.main(["live"]), 0)
            self.assertEqual([call.args for call in timer.alarm.call_args_list], [(180,), (0,)])
            self.assertEqual(out.getvalue(), "PASS synthetic inference live Luna and Sol\n")
        photo, profile = calls
        for item, model, limit in [(photo, "openai.gpt-6-luna", 512), (profile, "openai.gpt-6.2-sol", 2048)]:
            self.assertIs(item["store"], False)
            self.assertIs(item["stream"], False)
            self.assertEqual(item["model"], model)
            self.assertEqual(item["max_output_tokens"], limit)
            self.assertIs(item["text"]["format"]["strict"], True)
            self.assertEqual(item["text"]["format"]["type"], "json_schema")
            self.assertNotIn("tools", item)
        text, image = photo["input"][0]["content"]
        self.assertIn("written-sol-wire", text["text"])
        self.assertEqual(image["type"], "input_image")
        png = base64.b64decode(image["image_url"].split(",")[1], validate=True)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        prompt, = profile["input"][0]["content"]
        self.assertIn("Black and white checkerboard", prompt["text"])
        self.assertIn("written-sol-terms", prompt["text"])
        self.assertNotIn("image_url", prompt)

    def test_ecs_relative_task_credentials_only(self):
        env = dict(AWS_REGION="us-east-1", AWS_EXECUTION_ENV="AWS_ECS_FARGATE",
                   AWS_CONTAINER_CREDENTIALS_RELATIVE_URI="/v2/credentials/00000000-0000-0000-0000-000000000000",
                   AWS_CONTAINER_CREDENTIALS_FULL_URI="https://example.invalid", AWS_PROFILE="ambient")
        module = Mock()
        with patch.dict(smoke.sys.modules, {"botocore.credentials": module}):
            for change in [dict(AWS_REGION="us-west-1"), dict(AWS_EXECUTION_ENV=""),
                           dict(AWS_CONTAINER_CREDENTIALS_RELATIVE_URI="//example.invalid"),
                           dict(AWS_CONTAINER_CREDENTIALS_RELATIVE_URI="/v2/credentials/../etc")]:
                with patch.dict(smoke.os.environ, {**env, **change}, clear=True), self.assertRaises(RuntimeError):
                    smoke.task_credentials()
            module.ContainerProvider.assert_not_called()
            with patch.dict(smoke.os.environ, env, clear=True):
                token = module.ContainerProvider.return_value.load.return_value.get_frozen_credentials.return_value
                self.assertIs(smoke.task_credentials(), token)
                module.ContainerProvider.assert_called_once_with(environ={
                    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": env["AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"]})
                token.token = None
                with self.assertRaises(RuntimeError):
                    smoke.task_credentials()

    def test_sigv4_transport_uses_exact_signed_bytes_and_never_redirects_or_retries(self):
        auth, request = Mock(), Mock()
        req = request.AWSRequest.return_value
        req.headers = {"Authorization": "fixture"}
        client = self.enterContext(patch.object(smoke, "HTTPSConnection"))
        self.enterContext(patch.dict(smoke.sys.modules,
            {"botocore.auth": auth, "botocore.awsrequest": request}))
        connection = client.return_value
        reply = connection.getresponse.return_value
        reply.status = 200
        reply.read.return_value = b'{"status":"completed"}'
        self.assertEqual(smoke.post("temporary", b"fixture"), {"status": "completed"})
        auth.SigV4Auth.assert_called_once_with("temporary", "bedrock-mantle", "us-east-1")
        auth.SigV4Auth.return_value.add_auth.assert_called_once_with(req)
        self.assertEqual(request.AWSRequest.call_args.kwargs["url"],
                         "https://bedrock-mantle.us-east-1.api.aws/openai/v1/responses")
        client.assert_called_once_with("bedrock-mantle.us-east-1.api.aws", timeout=100)
        connection.request.assert_called_once_with("POST", "/openai/v1/responses",
            body=request.AWSRequest.call_args.kwargs["data"], headers=req.headers)
        reply.read.return_value = b"x" * (smoke.LIMIT + 1)
        with self.assertRaises(ValueError):
            smoke.post("temporary", b"fixture")
        for status in (301, 307, 403, 429, 503):
            reply.status = status
            with self.assertRaises(RuntimeError):
                smoke.post("temporary", b"fixture")
        self.assertEqual(connection.request.call_count, 7)
        self.assertEqual(connection.close.call_count, 7)

    def test_failed_luna_never_advances_to_sol_or_logs_raw_output(self):
        fixture = smoke.offline(b'{"model":"openai.gpt-6-luna"}')
        for bad in [dict(status="incomplete"), dict(fixture, store=True), dict(fixture, output=[]),
                    dict(fixture, output=fixture["output"] * 2), RuntimeError("private-error")]:
            with (patch.object(smoke, "post", side_effect=[bad]) as send, patch.object(smoke, "signal"),
                  patch.object(smoke, "task_credentials"), redirect_stdout(StringIO()) as out):
                self.assertEqual(smoke.main(["live"]), 1)
                self.assertEqual(send.call_count, 1)
                self.assertEqual(out.getvalue(), "FAIL synthetic inference live Luna\n")
        for invalid in [[[1, "unrelated"]], [[True, "Black white squares"]], [[4, "black white checkerboard"]]]:
            fixture["output"][0]["content"][0]["text"] = json.dumps({"o": invalid})
            with self.assertRaises(ValueError):
                smoke.observe(lambda _: fixture)

    def test_disallow_unsupported_findings_and_ungrounded_evidence(self):
        for groups in [[["context", 2, 3]], [["diagnostic", 2, 3, 4]], [["diagnostic", 2, 3, 2]],
                       [["diagnostic", 1, 2, 3]], [["diagnostic", 2]], [["diagnostic", 2, 3.0]]]:
            fixture = smoke.offline(b'{"model":"openai.gpt-6.2-sol"}')
            text = fixture["output"][0]["content"][0]
            result = json.loads(text["text"])
            result["terms"][0]["c"][0]["r"] = groups
            text["text"] = json.dumps(result)
            with self.assertRaises(ValueError):
                smoke.investigate(lambda _: fixture, "black white checkerboard")
