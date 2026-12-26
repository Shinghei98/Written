"""Count a single synthetic request per model, including partial failure, without logging payloads."""
import json
import re
import signal
import sys

import rehearse
import smoke


def rejection(body):
    # AWS errors can echo inputs. Only fixed categories may leave this process.
    error = body[:8192].decode("utf-8", "replace").lower()
    for phrase, category in [
        ("invalid_payment_instrument", "payment_method"), ("invalid payment", "payment_method"),
        ("payment instrument", "payment_method"), ("payment method", "payment_method"),
        ("geo_location", "location"), ("geographic", "location"), ("country", "location"),
        ("account verification", "account_verification"), ("account is not authorized", "account_access"),
        ("not available for this account", "account_access"), ("contact aws sales", "account_access"),
        ("agreement_pending", "agreement_pending"), ("still being processed", "agreement_pending"),
        ("pending", "agreement_pending"), ("agreement_failed", "agreement_failed"),
        ("marketplace", "marketplace"), ("subscription", "subscription"),
        ("not authorized to perform", "iam"), ("signature", "signature"),
        ("authentication_error", "authentication"), ("invalid_token", "authentication"),
        ("permission_denied_error", "access_denied"), ("access_denied", "access_denied"),
        ("access denied", "access_denied"), ("unauthorized", "unauthorized"),
        ("model access", "model_access"), ("throttl", "throttled"), ("quota", "quota"),
        ("invalid_request", "invalid_request"), ("schema", "schema"), ("accessdenied", "access_denied"),
    ]:
        if phrase in error:
            return category
    return "unclassified"


def run():
    original = smoke.post
    connection = smoke.HTTPSConnection
    attempts = []
    handoff = "integrated"

    class Observed(connection):
        def getresponse(self):
            response = super().getresponse()
            item = attempts[-1]
            item["http"] = response.status
            if response.status != 200:
                # Keep only an AWS request UUID for support, never arbitrary headers or payloads.
                for header in ("x-amzn-requestid", "x-amz-request-id", "x-request-id"):
                    value = response.getheader(header, "")
                    if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
                        item["requestId"] = value
                        break
                item["reason"] = rejection(response.read(8192))
            return response

    def send(credentials, body):
        model = json.loads(body)["model"]
        if model not in (smoke.LUNA, smoke.SOL) or any(t["model"] == model for t in attempts):
            raise RuntimeError("Repeated or unexpected model")
        item = {"model": model}
        attempts.append(item)
        reply = original(credentials, body)
        usage = reply.get("usage") or {}
        for key in ("input_tokens", "output_tokens"):
            if type(usage.get(key)) is int:
                item[key] = usage[key]
        item["completed"] = reply.get("status") == "completed"
        return reply

    smoke.post = send
    smoke.HTTPSConnection = Observed
    try:
        code = rehearse.main(["bedrock"])
        # A rejected first request must not hide the access status of the second model.
        # Use the separate fixed test with the known synthetic observation once.
        if [a["model"] for a in attempts] == [smoke.LUNA] and code != 0:
            handoff = "independent_sol"
            signal.signal(signal.SIGALRM, smoke.timeout)
            signal.alarm(120)
            try:
                credentials = smoke.task_credentials()
                smoke.investigate(lambda body: send(credentials, body), "Black and white checkerboard")
            except Exception:
                pass
            finally:
                signal.alarm(0)
        print(json.dumps({"meter": attempts, "path": handoff}, separators=(",", ":")))
        return code
    finally:
        smoke.post = original
        smoke.HTTPSConnection = connection


if __name__ == "__main__":
    sys.exit(run())
