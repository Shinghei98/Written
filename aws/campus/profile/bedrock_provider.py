"""One guarded Bedrock submission per reader call, with no transport replay.

The existing reader owns evidence checks and claim validation. This transport
owns the wire schema, image bytes, task-role signing and bounded response stream.
"""
from __future__ import annotations

import base64
from collections import Counter, defaultdict
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
import json
from pathlib import Path
import re
import socket
from threading import Lock, Timer
from time import monotonic
from typing import NamedTuple

from jsonschema import Draft202012Validator

import anchor_review
import direct_claims
import origin_match
import run_sol_analysis as sol
import smoke
import sol_wire


# Output reservations match docs/campus-capacity.html. Never trim an input to fit.
_LIMITS = {"vision": (4000, 420), "extract": (4000, 420), "anchors": (32000, 720), "fusion": (32000, 720), "origin": (2000, 45)}
_MAX_BODY = 24 * 1024**2
_MAX_EVENT = 2 * 1024**2
_MAX_STREAM = 32 * 1024**2
_IDLE = 90


class BedrockError(sol.AnalysisError):
    """Fixed diagnostics only. An ambiguous submission must be reconciled before retry."""

    def __init__(self, code, *, ambiguous=False, status=None, request_id=None, retry_after=None):
        super().__init__("bedrock-" + code)
        self.code, self.ambiguous = code, ambiguous
        self.status, self.request_id, self.retry_after = status, request_id, retry_after


class _Route(NamedTuple):
    host: str
    service: str
    model: str
    stream: bool
    path: str = smoke.PATH


def _route(selected, lane):
    # Pin the route for the entire job. The model recorded by the reader must
    # exactly match its approved target. No provider, Region or model fallback.
    vision = lane in ("vision", "extract")
    if selected == "gpt-6.2-sol":
        return _Route(smoke.HOST, smoke.SERVICE, smoke.LUNA if vision else smoke.SOL, True)
    if selected == "gpt-6.1-sol":
        # The Luna model card specifies non-streaming requests for JSON Schema.
        return _Route("bedrock-runtime.us-east-1.amazonaws.com", "bedrock",
                      "us.openai.gpt-6-luna" if vision else "us.openai.gpt-6.1-sol", not vision)
    raise BedrockError("unsupported-route")


def _packet(prompt, schema, model, images, image_hashes, selected):
    if selected != sol.MODEL:
        raise BedrockError("changed-route")
    if schema == sol.VISION and model == smoke.LUNA.removeprefix("openai.") and 1 <= len(images) <= 25:
        lane = "vision"
    elif schema == anchor_review.CANDIDATES and model == smoke.LUNA.removeprefix("openai.") and not images:
        lane = "extract"
    elif schema == anchor_review.inference_schema() and model == selected and not images:
        lane = "anchors"
    elif schema == direct_claims.schema() and model == selected and not images:
        lane = "fusion"
    elif schema == origin_match._SCHEMA and model == selected and not images:
        lane = "origin"
    else:
        raise BedrockError("invalid-reader")
    route = _route(selected, lane)
    if len(images) != len(image_hashes) or not prompt or len(prompt) > _MAX_BODY:
        raise BedrockError("invalid-input")
    packet = (sol_wire.Request(prompt, schema) if lane in ("origin", "extract", "anchors")
              else sol_wire.prepare(prompt, schema))
    content = [dict(type="input_text", text=packet.prompt)]
    remaining = _MAX_BODY - len(packet.prompt.encode())
    for path, expected in zip(images, image_hashes, strict=True):
        path = Path(path)
        if path.is_symlink() or not path.is_file():
            raise BedrockError("invalid-image")
        with path.open("rb") as f:
            data = f.read(4 * 1024**2 + 1)
        if (len(data) > 4 * 1024**2 or not data.startswith(b"\xff\xd8\xff")
                or sha256(data).hexdigest() != expected):
            raise BedrockError("invalid-image")
        remaining -= 4 * ((len(data)+2)//3)
        if remaining < 0:
            raise BedrockError("request-limit")
        content.append(dict(type="input_image", image_url="data:image/jpeg;base64," +
                            base64.b64encode(data).decode("ascii")))
    request = dict(model=route.model, store=False, stream=route.stream, max_output_tokens=_LIMITS[lane][0],
                   reasoning=dict(effort=sol._effort(model)), input=[dict(role="user", content=content)],
                   text=dict(format=dict(type="json_schema", strict=True, name=lane, schema=packet.schema)))
    body = json.dumps(request, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(body) > _MAX_BODY:
        raise BedrockError("request-limit")
    return lane, packet, body, route


def _decode(data):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate-field")
        return obj

    def invalid(_):
        raise ValueError("invalid-number")
    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def _stream(response):
    """Consume SSE without accumulating deltas. Only a complete final object is trusted."""
    total = size = 0
    fields = []
    while True:
        line = response.readline(_MAX_EVENT + 1)
        total += len(line)
        size += len(line)
        if size > _MAX_EVENT or total > _MAX_STREAM:
            raise ValueError("stream-limit")
        if not line:
            raise EOFError("missing-completion")
        if line.startswith(b"data:"):
            fields.append(line[5:].strip())
        if line.strip(b"\r\n"):
            continue
        size = 0
        if not fields:
            continue
        event = _decode(b"\n".join(fields))
        fields.clear()
        kind = event["type"]
        if kind in {"error", "response.failed", "response.incomplete", "response.cancelled"}:
            raise ValueError("failed-stream")
        if kind == "response.completed":
            return event["response"]


def _headers(body, route):
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    request = AWSRequest(method="POST", url=f"https://{route.host}{route.path}", data=body,
                         headers={"Content-Type": "application/json", "Host": route.host,
                                  "Accept": "text/event-stream" if route.stream else "application/json"})
    # Re-fetch credentials per submission. No developer profiles or bearer tokens.
    SigV4Auth(smoke.task_credentials(), route.service, smoke.REGION).add_auth(request)
    return dict(request.headers.items())


def _abort(sock):
    # A periodic SSE heartbeat can keep a read alive indefinitely despite an idle timeout.
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _request_id(response):
    for header in ("x-amzn-requestid", "x-amz-request-id", "x-request-id"):
        value = response.getheader(header, "")
        if re.fullmatch(r"[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}", value, re.ASCII):
            return value


def _invoke(body, timeout, authorize, route):
    deadline = monotonic() + timeout
    connection = HTTPSConnection(route.host, timeout=min(10, timeout))
    timer = None
    status = request_id = None
    try:
        try:
            headers = _headers(body, route)
            connection.connect()
            sock = connection.sock
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            sock.settimeout(min(_IDLE, remaining))
        except Exception:
            raise BedrockError("preflight") from None
        authorize()
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise BedrockError("preflight-timeout")
        timer = Timer(remaining, _abort, args=(sock,))
        timer.daemon = True
        timer.start()
        try:
            connection.request("POST", route.path, body=body, headers=headers)
            with connection.getresponse() as response:
                status = response.status
                request_id = _request_id(response)
                if status != 200:
                    retry = response.getheader("Retry-After", "")
                    rejected = status in {400, 401, 403, 404, 413, 422, 429}
                    raise BedrockError("rejected" if rejected else "uncertain", status=status,
                                       request_id=request_id, ambiguous=not rejected,
                                       retry_after=int(retry) if re.fullmatch(r"[0-9]{1,6}", retry) else None)
                mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
                if route.stream and mime == "text/event-stream":
                    reply = _stream(response)
                elif not route.stream and mime == "application/json":
                    data = response.read(_MAX_EVENT + 1)
                    if len(data) > _MAX_EVENT:
                        raise ValueError("response-limit")
                    reply = _decode(data)
                else:
                    raise ValueError("invalid-content-type")
                if monotonic() >= deadline:
                    raise TimeoutError
                return reply, request_id
        except (OSError, HTTPException, EOFError, ValueError, KeyError, TypeError, RecursionError) as error:
            reason = "timeout" if isinstance(error, TimeoutError) or monotonic() >= deadline else "uncertain"
            raise BedrockError(reason, ambiguous=True, status=status, request_id=request_id) from None
    finally:
        if timer:
            timer.cancel()
        connection.close()


def _answer(reply, packet, lane):
    if (reply.get("status") != "completed" or reply.get("error") is not None
            or reply.get("incomplete_details") is not None or reply.get("store", False) is not False):
        raise ValueError("incomplete-response")
    message, = [item for item in reply["output"] if item["type"] != "reasoning"]
    part, = message["content"]
    if (message["type"] != "message" or message["role"] != "assistant"
            or message.get("status", "completed") != "completed" or part["type"] != "output_text"):
        raise ValueError("invalid-response")
    raw = _decode(part["text"])
    if lane in ("origin", "extract", "anchors"):
        if not Draft202012Validator(packet.schema).is_valid(raw):
            raise ValueError("invalid-" + lane)
        return raw
    # direct_claims validates individual rows and citations against the exact job.
    return sol_wire.expand(packet.schema, raw)


def _counts(reply):
    usage = reply.get("usage")
    if not isinstance(usage, dict):
        return {}
    details = usage.get("input_tokens_details")
    counts = {k: usage.get(k) for k in ("input_tokens", "output_tokens")}
    if isinstance(details, dict):
        counts["cached_input_tokens"] = details.get("cached_tokens")
    return {k: v for k, v in counts.items() if type(v) is int and v >= 0}


class BedrockProvider:
    """One provider per import. send(body) supplies an offline Responses fixture."""

    def __init__(self, verify=None, *, send=None):
        self.verify, self.send = verify, send
        self._selected = sol.MODEL
        self._totals, self._lock = defaultdict(Counter), Lock()

    def metrics(self):
        with self._lock:
            return {lane: dict(counts) for lane, counts in self._totals.items()}

    def __call__(self, prompt, schema, images, *, model, usage=None, timeout=None, image_hashes=()):
        try:
            lane, packet, body, route = _packet(prompt, schema, model, images, image_hashes, self._selected)
        except (TypeError, ValueError, OSError, KeyError, AttributeError):
            raise BedrockError("invalid-input") from None
        ceiling = _LIMITS[lane][1]
        if timeout is not None and (type(timeout) not in (int, float) or not 0 < timeout <= float("inf")):
            raise BedrockError("invalid-timeout")
        timeout = min(timeout or ceiling, ceiling)

        def authorize():
            if self.verify is not None and self.verify() is False:
                raise BedrockError("superseded")
            if sol.MODEL != self._selected:
                raise BedrockError("changed-route")
            with self._lock:
                self._totals[lane]["attempts"] += 1

        if self.send is None:
            reply, request_id = _invoke(body, timeout, authorize, route)
        else:
            authorize()
            reply, request_id = self.send(body), None
        try:
            counts = _counts(reply)
            with self._lock:
                self._totals[lane].update(counts)
            if usage is not None:
                usage.update(counts)
            if "model" in reply and reply["model"] not in (route.model, "openai." + model, model):
                raise ValueError("different-model")
            return _answer(reply, packet, lane)
        except (ValueError, AttributeError, KeyError, TypeError, RecursionError):
            raise BedrockError("invalid-response", ambiguous=True, status=200, request_id=request_id) from None
