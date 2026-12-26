"""No network calls. Exercise the exact two-request ceiling and sanitized model errors."""
from contextlib import redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import patch

import meter
import smoke


class Meter(TestCase):
    def exercise(self, deny):
        calls = []

        class Connection:
            status = 403

            def getresponse(self):
                return self

            def getheader(self, header, default):
                return {"x-amzn-requestid": "do-not-log",
                        "x-request-id": "00000000-1111-2222-3333-444444444444"}.get(header, default)

            def read(self, size):
                return b"invalid_payment_instrument do-not-log"

        def fake(credentials, body):
            model = json.loads(body)["model"]
            calls.append(model)
            if model in deny:
                smoke.HTTPSConnection().getresponse()
                raise ValueError("do-not-log")
            reply = smoke.offline(body)
            reply["usage"] = {"input_tokens": 23, "output_tokens": 5, "private": "do-not-log"}
            return reply

        def profile(args):
            self.assertEqual(args, ["bedrock"])
            send = lambda body: smoke.post(None, body)
            try:
                obs = smoke.observe(send)
                smoke.investigate(send, obs)
                return 0
            except ValueError:
                return 1
            finally:
                with self.assertRaises(RuntimeError):
                    smoke.observe(send)

        output = StringIO()
        with patch.object(smoke, "HTTPSConnection", Connection), patch.object(smoke, "post", fake), \
             patch.object(meter.rehearse, "main", profile), patch.object(smoke, "task_credentials"), \
             patch.object(meter, "signal"), redirect_stdout(output):
            self.assertEqual(meter.run(), int(bool(deny)))
            self.assertIs(smoke.post, fake)
            self.assertIs(smoke.HTTPSConnection, Connection)
        self.assertEqual(calls, [smoke.LUNA, smoke.SOL])
        self.assertNotIn("do-not-log", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report["path"], "independent_sol" if smoke.LUNA in deny else "integrated")
        for model, item in zip(calls, report["meter"], strict=True):
            if model in deny:
                self.assertEqual(item, dict(model=model, http=403, reason="payment_method",
                                            requestId="00000000-1111-2222-3333-444444444444"))
            else:
                self.assertEqual(item, dict(model=model, completed=True, input_tokens=23, output_tokens=5))

    def test_no_duplicate_call_when_either_model_is_denied(self):
        for deny in ([], [smoke.LUNA], [smoke.SOL], [smoke.LUNA, smoke.SOL]):
            with self.subTest(deny=deny):
                self.exercise(deny)

    def test_unknown_rejection_drops_detail(self):
        self.assertEqual(meter.rejection(b"untrusted body"), "unclassified")

    def test_account_restriction_is_more_specific_than_generic_access_denial(self):
        self.assertEqual(meter.rejection(b'permission_denied_error: not available for this account'),
                         "account_access")
        self.assertEqual(meter.rejection(b'authentication_error: do-not-log'), "authentication")
        self.assertEqual(meter.rejection(b'permission_denied_error: do-not-log'), "access_denied")
