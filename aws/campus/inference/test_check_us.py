"""Offline verification of the two-request US inference probe."""
from io import BytesIO
import json
from unittest import TestCase

import check_us
import smoke


class USCheck(TestCase):
    def test_handoff(self):
        calls = []

        def send(body, stream, record):
            request = json.loads(body)
            self.assertEqual(request["model"], record["model"])
            self.assertIs(request["stream"], stream)
            self.assertFalse(request["store"])
            self.assertTrue(request["text"]["format"]["strict"])
            self.assertLessEqual(len(body), 8192)
            calls.append(request.copy())
            request["model"] = smoke.SOL if stream else smoke.LUNA
            return smoke.offline(json.dumps(request))

        result = check_us.run(send)
        self.assertEqual(result["path"], "integrated")
        self.assertTrue(all(row["validated"] for row in result["attempts"]))
        self.assertEqual([(c["model"], c["stream"], c["max_output_tokens"]) for c in calls],
                         [(check_us.LUNA, False, 512), (check_us.SOL, True, 2048)])
        self.assertIn("Black and white checkerboard", str(calls[1]))
        self.assertNotIn("base64", str(calls[1]))

    def test_unexpected_returned_model_invalidates_the_result(self):
        def send(body, stream, record):
            data = json.loads(body)
            data["model"] = smoke.SOL if stream else smoke.LUNA
            return dict(smoke.offline(json.dumps(data)), model="unexpected")

        result = check_us.run(send)
        self.assertFalse(any(row["validated"] for row in result["attempts"]))

    def test_rejected_luna_never_retried(self):
        calls = []

        def send(body, stream, record):
            calls.append(record["model"])
            record["http"] = 403
            raise ValueError("untrusted response")

        outcome = check_us.run(send)
        self.assertEqual(calls, [check_us.LUNA, check_us.SOL])
        self.assertEqual(outcome["path"], "independent_sol")
        self.assertFalse(any(row["validated"] for row in outcome["attempts"]))
        self.assertNotIn("untrusted", json.dumps(outcome))

    def test_incomplete_stream_is_never_success(self):
        prefix = b'event: response.created\ndata: {"type":"response.created"}\n\n'
        with self.assertRaises(ValueError):
            check_us.complete(BytesIO(prefix))
        end = b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
        self.assertEqual(check_us.complete(BytesIO(prefix+end)), {"status":"completed"})
