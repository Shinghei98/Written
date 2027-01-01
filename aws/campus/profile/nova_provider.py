"""US Nova Pro transport. No provider fallback, implicit retries or response logging."""
from __future__ import annotations

import base64
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from urllib.parse import quote

import anchor_review
import bedrock_provider as br
from bedrock_provider import BedrockError
import direct_claims
import origin_match
import run_sol_analysis as sol
from written_ontology.sol_pipeline import NOVA_MODEL


MAX_IMAGES = 20
_MAX_IMAGE_BYTES = 3_750_000
_MAX_OUTPUT = 8192
# A connection asks for a sparse uncertainty review. Reserve the rest of the
# turn for inference, two worker guards and publication. No extra submissions.
_SOURCE_SECONDS = 40
_SOURCE_LIMITS = {"extract": (768, 15), "anchors": (1536, _SOURCE_SECONDS)}
# Sign exactly the encoded REST path sent over HTTPS, using the ECS task role.
_ROUTE = br._Route("bedrock-runtime.us-east-1.amazonaws.com", "bedrock", NOVA_MODEL, False,
                   f"/model/{quote(NOVA_MODEL, safe='')}/converse")


def _lane(schema, images):
    if schema == sol.VISION and 1 <= len(images) <= MAX_IMAGES:
        return "vision"
    if not images:
        if schema == anchor_review.CANDIDATES:
            return "extract"
        if schema == anchor_review.inference_schema():
            return "anchors"
        if schema == direct_claims.schema():
            return "fusion"
        if schema == origin_match._SCHEMA:
            return "origin"
    raise BedrockError("invalid-reader")


def _body(lane, text, images, image_hashes, max_tokens):
    if (lane not in br._LIMITS or not isinstance(text, str) or not text.strip()
            or len(text) > br._MAX_BODY or len(images) != len(image_hashes)
            or len(images) > MAX_IMAGES or bool(images) != (lane == "vision")):
        raise BedrockError("invalid-input")
    limit = min(br._LIMITS[lane][0], _MAX_OUTPUT)
    if max_tokens is None:
        max_tokens = limit
    if type(max_tokens) is not int or not 0 < max_tokens <= limit:
        raise BedrockError("request-limit")
    content = [{"text": text}]
    remaining = br._MAX_BODY - len(text.encode())
    for path, expected in zip(images, image_hashes, strict=True):
        path = Path(path)
        if path.is_symlink() or not path.is_file():
            raise BedrockError("invalid-image")
        with path.open("rb") as file:
            data = file.read(_MAX_IMAGE_BYTES + 1)
        if (len(data) > _MAX_IMAGE_BYTES or not data.startswith(b"\xff\xd8\xff")
                or sha256(data).hexdigest() != expected):
            raise BedrockError("invalid-image")
        remaining -= 4 * ((len(data) + 2) // 3)
        if remaining < 0:
            raise BedrockError("request-limit")
        content.append({"image": {"format": "jpeg", "source": {"bytes": base64.b64encode(data).decode("ascii")}}})
    request = dict(messages=[dict(role="user", content=content)],
                   inferenceConfig=dict(maxTokens=max_tokens, temperature=0))
    body = json.dumps(request, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(body) > br._MAX_BODY:
        raise BedrockError("request-limit")
    return body


def _counts(reply):
    usage = reply["usage"]
    counts = {"input_tokens": usage["inputTokens"], "output_tokens": usage["outputTokens"]}
    if not all(type(n) is int and n >= 0 for n in counts.values()):
        raise ValueError("invalid-usage")
    return counts


def _text(reply):
    if (reply.get("stopReason") != "end_turn" or reply.get("modelId", NOVA_MODEL) != NOVA_MODEL
            or reply.get("model", NOVA_MODEL) != NOVA_MODEL or reply.get("error") is not None):
        raise ValueError("incomplete-response")
    message = reply["output"]["message"]
    part, = message["content"]
    if (message["role"] != "assistant" or not isinstance(part, dict)
            or set(part) != {"text"} or not isinstance(part["text"], str) or not part["text"].strip()):
        raise ValueError("invalid-response")
    return part["text"]


def _json_reply(text):
    # Accept a complete Markdown code block only. Never salvage embedded JSON
    # after extra prose, a partial generation, or a second proposed response.
    text = text.strip()
    fence = re.fullmatch(r"```(?:json)?(.*)```", text, re.I | re.S)
    data = br._decode(fence.group(1).strip() if fence else text)
    if not isinstance(data, dict):
        raise ValueError("invalid-document")
    json.dumps(data, allow_nan=False)
    return data


class NovaProvider:
    """One worker import, one guard per physical call. send(body) is for synthetic replay."""

    model = NOVA_MODEL

    def __init__(self, verify=None, *, send=None):
        self.verify, self.send = verify, send
        self._totals, self._lock = defaultdict(Counter), Lock()
        self._source_deadline = None

    def metrics(self):
        with self._lock:
            return {lane: dict(counts) for lane, counts in self._totals.items()}

    def _submit(self, lane, text, images, image_hashes, usage, timeout, max_tokens, parse, *, preliminary=False):
        try:
            body = _body(lane, text, images, image_hashes, max_tokens)
        except (TypeError, ValueError, OSError, KeyError, AttributeError):
            raise BedrockError("invalid-input") from None
        ceiling = br._LIMITS[lane][1]
        if timeout is not None and (type(timeout) not in (int, float) or not 0 < timeout < float("inf")):
            raise BedrockError("invalid-timeout")
        if preliminary:
            now = monotonic()
            if self._source_deadline is None:
                self._source_deadline = now + _SOURCE_SECONDS
            ceiling = min(_SOURCE_LIMITS[lane][1], self._source_deadline - now)
            if ceiling <= 0:
                raise BedrockError(lane + "-deadline")
        if self.send is None and self.verify is None:
            raise BedrockError("missing-guard")

        def authorize():
            if self.verify is not None and self.verify() is not True:
                raise BedrockError("superseded")
            if self.model != _ROUTE.model:
                raise BedrockError("changed-route")
            with self._lock:
                self._totals[lane]["attempts"] += 1

        if self.send is None:
            reply, request_id = br._invoke(body, min(timeout or ceiling, ceiling), authorize, _ROUTE)
        else:
            authorize()
            reply, request_id = self.send(body), None
        failure = "envelope"
        try:
            counts = _counts(reply)
            with self._lock:
                self._totals[lane].update(counts)
            if usage is not None:
                usage.update(counts)
            if reply.get("stopReason") == "max_tokens":
                failure = "truncated"
            elif reply.get("stopReason") in ("guardrail_intervened", "content_filtered"):
                failure = "filtered"
            content = _text(reply)
            if parse is None:
                return content
            failure = "format"
            raw = _json_reply(content)
            failure = "contract"
            return parse(raw)
        except (ValueError, AttributeError, KeyError, TypeError, RecursionError, IndexError, OverflowError):
            # Vetted enum only, never include provider content or exception text.
            code = lane + "-" + failure if preliminary else "invalid-response"
            raise BedrockError(code, ambiguous=True, status=200, request_id=request_id) from None

    def converse(self, lane, text, images=(), *, image_hashes=(), usage=None, timeout=None, max_tokens=None):
        """Return one complete text reply to a caller with its own response validator."""
        return self._submit(lane, text, images, image_hashes, usage, timeout, max_tokens, None)

    def __call__(self, prompt, schema, images, *, model, usage=None, timeout=None, image_hashes=()):
        import nova_profile

        if model != NOVA_MODEL:
            raise BedrockError("unsupported-route")
        try:
            lane = _lane(schema, images)
            packet = nova_profile.prepare(lane, prompt, schema)
        except (TypeError, ValueError, KeyError, AttributeError, RecursionError, IndexError):
            raise BedrockError("invalid-input") from None

        def parse(raw):
            return nova_profile.expand(lane, packet, raw)

        preliminary = lane in _SOURCE_LIMITS and nova_profile.source_request(packet) is True
        max_tokens = _SOURCE_LIMITS[lane][0] if preliminary else None
        return self._submit(lane, packet.prompt, images, image_hashes, usage, timeout, max_tokens, parse,
                            preliminary=preliminary)
