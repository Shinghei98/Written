"""Synthetic US Bedrock Responses handoff. Run once on a dedicated ECS task role only."""
import json
import re
import signal
import sys

import smoke


SOL = "us.openai.gpt-6.1-sol"
LUNA = "us.openai.gpt-6-luna"
HOST = "bedrock-runtime.us-east-1.amazonaws.com"


def complete(response):
    total = 0
    while True:
        line = response.readline(smoke.LIMIT + 1)
        total += len(line)
        if not line or len(line) > smoke.LIMIT or total > 2**20:
            raise ValueError("incomplete stream")
        if line.startswith(b"data:"):
            event = json.loads(line[5:].strip())
            if event["type"] == "response.completed":
                return event["response"]


def post(body, stream, record):
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    accept = "text/event-stream" if stream else "application/json"
    req = AWSRequest(method="POST", url="https://" + HOST + smoke.PATH, data=body,
                     headers={"Content-Type": "application/json", "Host": HOST, "Accept": accept})
    SigV4Auth(smoke.task_credentials(), "bedrock", "us-east-1").add_auth(req)
    con = smoke.HTTPSConnection(HOST, timeout=90)
    try:
        con.request("POST", smoke.PATH, body=body, headers=dict(req.headers.items()))
        with con.getresponse() as res:
            record["http"] = res.status
            rid = res.getheader("x-amzn-requestid", "")
            if re.fullmatch("[a-fA-F0-9-]{36}", rid):
                record["requestId"] = rid
            if res.status != 200:
                # Only fixed categories, never arbitrary responses or headers.
                text = res.read(8192).decode("utf-8", "ignore").lower()
                record["hints"] = [word for word in ("accessdenied", "validation", "signature",
                    "not authorized", "project", "inference-profile", "foundation-model",
                    "invokemodelwithresponsestream", "quota", "account", "payment", "marketplace",
                    "schema", "stream", "unsupported", "throttl", "region", "model id",
                    "invokemodel", "identity-based policy", "explicit deny", "subscription",
                    "not allowed", "payment instrument", "payment method", "invalid",
                    "not available", "not enabled", "not approved", "blocked", "restricted",
                    "not permitted", "not eligible", "verify", "verification", "expired", "approval",
                    "support", "customer service", "contact", "sales", "fraud", "unusual",
                    "use case", "country", "geographic", "location", "residen", "compliance",
                    "rate limit", "new account", "agreement", "billing", "access", "free tier",
                    "security", "activation", "pending", "under review", "openai",
                    "not supported", "market place", "try again", "allowlist", "denied") if word in text]
                raise ValueError("rejected")
            if stream:
                return complete(res)
            return json.loads(res.read(smoke.LIMIT))
    finally:
        con.close()


def run(send):
    attempts = []

    def submit(body):
        data = json.loads(body)
        model = {smoke.LUNA: LUNA, smoke.SOL: SOL}[data["model"]]
        if any(row["model"] == model for row in attempts):
            raise ValueError("duplicate")
        streaming = model == SOL
        data.update(model=model, stream=streaming, store=False,
                    max_output_tokens=2048 if streaming else 512)
        body = json.dumps(data, separators=(",", ":")).encode()
        if len(body) > 8192:
            raise ValueError("size")
        record = dict(model=model, stream=streaming)
        attempts.append(record)
        reply = send(body, streaming, record)
        if reply.get("model", model) not in (model, model.removeprefix("us."), model.removeprefix("us.openai.")):
            raise ValueError("different-model")
        for k in ("input_tokens", "output_tokens"):
            count = (reply.get("usage") or {}).get(k)
            if type(count) is int:
                record[k] = count
        return reply

    seen = None
    path = "integrated"
    for model in (LUNA, SOL):
        try:
            if model == LUNA:
                seen = smoke.observe(submit)
            else:
                if not seen:
                    path = "independent_sol"
                smoke.investigate(submit, seen or "Black and white checkerboard")
            attempts[-1]["validated"] = True
        except Exception as exc:
            if not attempts or attempts[-1]["model"] != model:
                attempts.append(dict(model=model))
            attempts[-1]["validated"] = False
            attempts[-1]["error"] = type(exc).__name__
            if str(exc) in ("citation-mismatch", "activity-mismatch", "visual-mismatch", "rejected"):
                attempts[-1]["reason"] = str(exc)
    return dict(path=path, attempts=attempts)


if __name__ == "__main__":
    if sys.argv[1:] != ["synthetic-us-sol61"]:
        raise SystemExit(2)
    signal.signal(signal.SIGALRM, smoke.timeout)
    signal.alarm(200)
    result = run(post)
    signal.alarm(0)
    print(json.dumps(result, separators=(",", ":")))
    raise SystemExit(0 if all(r["validated"] for r in result["attempts"]) else 1)
