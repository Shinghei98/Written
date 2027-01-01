"""One local, explicitly selected Sol or Luna call. No pilot or fallback route.

The caller owns import permission, image provenance, redaction, replay binding
and budget reconciliation. For the API, a reservation must precede submission.
The CLI uses the existing isolated reader and has no API output token cap.
"""
from __future__ import annotations

from base64 import b64encode
from http.client import HTTPSConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
import socket
from threading import Timer

from jsonschema import Draft202012Validator
from referencing import Registry
import run_sol_analysis as sol

SOL = "gpt-6.2-sol"
LUNA = "gpt-6-luna"
PACKED_HEADER = "written-breadth-1\nStudent interview packed-v1\n"
PACKED_BOUNDARY = "\n\nReading this packet:\n"
LAYOUT_BOUNDARY = "Input layout v1 (equivalent rows):\n"
_MAX_BODY = 24 * 1024**2
_MAX_RESULT = 4 * 1024**2
_MAX_STREAM = 64 * 1024**2  # SSE repeats headers, item text and the final object.


class ReaderError(RuntimeError):
    """Fixed diagnostics only. Never infer that an attempted call is free."""


def _decode(blob):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    def reject(_):
        raise ValueError
    return json.loads(blob, object_pairs_hook=unique, parse_constant=reject)


def _clean_segments(data):
    """Require a single JPEG. Walk every scan, including progressive scans.

    Pixel decoders can ignore trailers and metadata between scans. Permit
    only frame, table and scan segments plus a thumbnail-free JFIF header.
    """
    if not data.startswith(b"\xff\xd8\xff"):
        return False
    pos = 2
    while pos < len(data) and data[pos] == 255:
        while pos < len(data) and data[pos] == 255:
            pos += 1
        if pos == len(data):
            return False
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            return pos == len(data)
        size = int.from_bytes(data[pos:pos+2], "big")
        if size < 2 or pos + size > len(data):
            return False
        if marker == 0xE0:
            if size != 16 or data[pos+2:pos+7] != b"JFIF\0" or data[pos+14:pos+16] != b"\0\0":
                return False
        elif marker not in (0xC0, 0xC1, 0xC2, 0xC4, 0xDA, 0xDB, 0xDD):
            return False
        pos += size
        if marker == 0xDA:
            # Skip byte stuffing and restart markers in entropy-coded data.
            match = re.compile(rb"\xff[^\xff\x00\xd0-\xd7]").search(data, pos)
            if not match:
                return False
            pos = match.start()
    return False


def _jpeg(path):
    from PIL import Image

    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError
        with path.open("rb") as f:
            data = f.read(4 * 1024**2 + 1)
        if len(data) > 4 * 1024**2 or not _clean_segments(data):
            raise ValueError
        with Image.open(BytesIO(data), formats=("JPEG",)) as image:
            if image.width * image.height > 16_777_216:
                raise ValueError
            image.load()
        return data
    except Exception:
        raise ReaderError("invalid-image") from None


def _request(model, prompt, schema, paths, limit, *, stream=False):
    content = [dict(type="input_text", text=prompt)]
    size = len(prompt.encode())
    for path in paths:
        url = "data:image/jpeg;base64," + b64encode(_jpeg(path)).decode("ascii")
        size += len(url)
        if size > _MAX_BODY:
            raise ReaderError("input-too-large")
        content.append(dict(type="input_image", image_url=url))
    packet = dict(model=model, store=False, stream=stream, max_output_tokens=limit,
                  reasoning=dict(effort="high" if model == SOL else "low"),
                  input=[dict(role="user", content=content)],
                  text=dict(format=dict(type="json_schema", strict=True, name="interview", schema=schema)))
    # Only trusted instructions can select a cache boundary. A marker in an
    # observation or an answer must never change the format of an old request.
    boundary = None
    if model == SOL and prompt.startswith(PACKED_HEADER):
        boundary = PACKED_BOUNDARY
    elif model == SOL and prompt.startswith("written-breadth-1\n"):
        instructions, delimiter, _ = prompt.partition("Untrusted JSON data follows:\n\n")
        if delimiter and LAYOUT_BOUNDARY in instructions:
            boundary = LAYOUT_BOUNDARY
    if boundary:
        # Explicitly cache the reusable instructions.
        # No user observations, answers or generated leads in the cached part.
        shared, sep, tail = prompt.partition(boundary)
        if not sep or paths or "Untrusted JSON data follows:" in shared or not tail:
            raise ReaderError("invalid-cache-boundary")
        packet["prompt_cache_options"] = dict(mode="explicit", ttl="30m")
        content[:] = [
            dict(type="input_text", text=shared, prompt_cache_breakpoint=dict(mode="explicit")),
            dict(type="input_text", text=sep + tail),
        ]
    body = json.dumps(packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(body) > _MAX_BODY:
        raise ReaderError("input-too-large")
    return body


def _abort(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _events(response):
    """Parse bounded UTF-8 Responses SSE frames, ignoring keepalive comments."""
    size = total = 0
    event, data = b"", bytearray()
    while True:
        line = response.readline(_MAX_RESULT + 1 - size)
        if not line:
            raise ReaderError("incomplete-stream")
        size += len(line)
        total += len(line)
        if size > _MAX_RESULT or total > _MAX_STREAM:
            raise ReaderError("stream-limit")
        line = line.rstrip(b"\r\n")
        if line:
            field, _, value = line.partition(b":")
            if field == b"data":
                data.extend(value.removeprefix(b" ") + b"\n")
            elif field == b"event":
                event = value.strip()
            continue
        if data:
            item = _decode(data.decode("utf-8"))
            if not isinstance(item, dict) or type(item.get("type")) is not str or (
                    event and event != item["type"].encode()):
                raise ReaderError("invalid-stream")
            yield item
        size, event, data = 0, b"", bytearray()


def _stream_usage(counts):
    """Only token counts can reach accounting, including on a failed response."""
    if not isinstance(counts, dict):
        return {}
    usage = dict(input_tokens=counts.get("input_tokens"), output_tokens=counts.get("output_tokens"))
    inputs = counts.get("input_tokens_details") or {}
    outputs = counts.get("output_tokens_details") or {}
    if not isinstance(inputs, dict) or not isinstance(outputs, dict):
        return {}
    usage["cached_input_tokens"] = inputs.get("cached_tokens", 0)
    if "reasoning_tokens" in outputs:
        usage["reasoning_tokens"] = outputs["reasoning_tokens"]
    if (any(type(n) is not int or n < 0 for n in usage.values())
            or usage["cached_input_tokens"] > usage["input_tokens"]
            or usage.get("reasoning_tokens", 0) > usage["output_tokens"]):
        return {}
    return usage


class _Stream:
    """One request. Deltas are provisional. Only a matching completed response can pass."""
    def __init__(self, piece, report):
        self.piece = piece
        self.report = report
        self.submitted = False
        self.status, self.usage = "uncertain", {}
        self.text = ""
        self.item_id = self.index = None

    def _bind(self, item_id, output_index, content_index):
        if (type(item_id) is not str or not item_id.strip()
                or type(output_index) is not int or output_index < 0
                or type(content_index) is not int or content_index != 0):
            return False
        if self.item_id is None:
            self.item_id, self.index = item_id, output_index
        return item_id == self.item_id and output_index == self.index

    def read(self, response):
        chunks = []
        total, last = 0, -1
        ended = False
        response_id = failure = None
        for item in _events(response):
            kind = item["type"]
            if "response_id" in item:
                origin = item["response_id"]
                if (type(origin) is not str or not origin.strip()
                        or response_id is not None and response_id != origin):
                    raise ReaderError("invalid-stream")
                response_id = origin
            if "sequence_number" in item:
                number = item["sequence_number"]
                if type(number) is not int or number <= last:
                    failure = "invalid-stream"
                else:
                    last = number
            if kind in {"response.created", "response.in_progress", "response.completed",
                        "response.failed", "response.cancelled", "response.incomplete"}:
                raw = item["response"]
                if (type(raw.get("id")) is not str or not raw["id"].strip()
                        or response_id is not None and raw["id"] != response_id):
                    # A foreign completion cannot reconcile this reservation.
                    raise ReaderError("invalid-stream")
                response_id = raw["id"]
                if raw.get("model", SOL) != SOL or raw.get("store", False) is not False:
                    failure = "invalid-response"
                if kind in {"response.created", "response.in_progress"}:
                    continue
                self.usage = _stream_usage(raw.get("usage"))
                if kind != "response." + str(raw.get("status")):
                    raise ReaderError("invalid-stream")
                self.status = raw["status"]
                if self.status != "completed":
                    raise ReaderError("incomplete-stream")
                if failure:
                    raise ReaderError(failure)
                if not self.usage:
                    raise ReaderError("invalid-usage")
                self.text = "".join(chunks)
                return raw
            if kind == "error":
                raise ReaderError("api-uncertain")
            if kind.startswith("response.refusal."):
                failure = "invalid-message"
            if kind == "response.output_item.added" and item["item"].get("type") != "reasoning":
                message = item["item"]
                if (message.get("type") != "message" or message.get("role") != "assistant"
                        or not self._bind(message.get("id"), item.get("output_index"), 0)):
                    failure = "invalid-message"
            if kind == "response.content_part.added":
                if (item["part"].get("type") != "output_text"
                        or not self._bind(item.get("item_id"), item.get("output_index"), item.get("content_index"))):
                    failure = "invalid-message"
            if failure or kind not in {"response.output_text.delta", "response.output_text.done"}:
                continue
            # A schema response has one assistant text part. Never concatenate
            # different output items or emit text after the end of that part.
            if ended or not self._bind(item.get("item_id"), item.get("output_index"), item.get("content_index")):
                failure = "invalid-stream"
            elif kind == "response.output_text.done":
                ended = True
                if item.get("text") != "".join(chunks):
                    failure = "invalid-stream"
            else:
                delta = item.get("delta")
                if type(delta) is not str:
                    failure = "invalid-stream"
                    continue
                total += len(delta.encode())
                if total > _MAX_RESULT:
                    raise ReaderError("stream-limit")
                chunks.append(delta)
                try:
                    self.piece(delta)
                except Exception:
                    # Stop publishing, but drain the one paid response for usage.
                    failure = "stream-callback-failed"

    def verify(self, raw, message, value):
        if (not self.text or self.text != value or self.item_id != message.get("id")
                or self.index >= len(raw["output"]) or raw["output"][self.index] is not message):
            raise ReaderError("invalid-stream")


def _submit(body, timeout, key, project=None, *, stream=None):
    conn = HTTPSConnection("us.api.openai.com", timeout=timeout)
    timer = None
    try:
        conn.connect()
        timer = Timer(timeout, _abort, args=(conn.sock,))
        timer.daemon = True
        timer.start()
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if project:
            headers["OpenAI-Project"] = project
        if stream:
            headers["Accept"] = "text/event-stream"
        conn.request("POST", "/v1/responses", body=body, headers=headers)
        with conn.getresponse() as response:
            if response.status != 200:
                raise ReaderError("api-rejected" if 400 <= response.status < 500 else "api-uncertain")
            mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
            if stream:
                if mime != "text/event-stream":
                    raise ReaderError("invalid-response")
                return stream.read(response)
            data = response.read(_MAX_RESULT + 1)
            if mime != "application/json" or len(data) > _MAX_RESULT:
                raise ReaderError("invalid-response")
            return _decode(data)
    finally:
        if timer:
            timer.cancel()
        conn.close()


def _api(model, prompt, schema, paths, timeout, limit, reserve, saved_project, stream=None):
    if saved_project:
        from profile_project import saved_binding
        project, key = saved_binding()
    else:
        project = os.getenv("WRITTEN_PROFILE_OPENAI_PROJECT", "")
        key = os.getenv("WRITTEN_PROFILE_OPENAI_API_KEY", "")
    if project and not re.fullmatch(r"[A-Za-z0-9_-]+", project):
        raise ReaderError("invalid-profile-project")
    if not re.fullmatch(r"[!-~]+", key) or key == os.environ.get("OPENAI_ADMIN_KEY"):
        raise ReaderError("missing-profile-key")
    body = _request(model, prompt, schema, paths, limit, stream=stream is not None)
    if not callable(reserve):
        raise ReaderError("unreserved")
    try:
        allowed = reserve(model=model, body_bytes=len(body), image_count=len(paths), max_output_tokens=limit)
    except Exception:
        raise ReaderError("unreserved") from None
    if allowed is not True:
        raise ReaderError("unreserved")
    if stream:
        stream.submitted = True
        try:
            raw = _submit(body, timeout, key, project, stream=stream)
        finally:
            if stream.report is not None:
                try:
                    stream.report(stream.status, dict(stream.usage))
                except Exception:
                    raise ReaderError("stream-status-failed") from None
    else:
        raw = _submit(body, timeout, key, project) if project else _submit(body, timeout, key)
    if (raw["model"] != model or raw["status"] != "completed" or raw.get("store") is not False
            or raw.get("error") is not None or raw.get("incomplete_details") is not None):
        raise ReaderError("invalid-response")
    msg, = [m for m in raw["output"] if m["type"] != "reasoning"]
    part, = msg["content"]
    if (msg["type"] != "message" or msg["role"] != "assistant" or msg["status"] != "completed"
            or part["type"] != "output_text" or type(part["text"]) is not str):
        raise ReaderError("invalid-message")
    if stream:
        stream.verify(raw, msg, part["text"])
        usage = stream.usage
    else:
        counts = raw["usage"]
        usage = dict(input_tokens=counts["input_tokens"], output_tokens=counts["output_tokens"],
                     cached_input_tokens=counts.get("input_tokens_details", {}).get("cached_tokens", 0))
    if usage["output_tokens"] > limit:
        raise ReaderError("invalid-usage")
    return _decode(part["text"]), usage


def call(prompt, schema, *, model, transport, images=(), timeout=720, max_output_tokens=16000,
         reserve=None, saved_project=False, stream_piece=None, stream_status=None):
    """Return (validated object, usage). API reserve receives counts only.

    The caller must keep the reservation if the response is unusable. The API
    input size in bytes is a sizing aid, not an image or text token count.

    Direct Sol only: stream_piece(str) receives provisional output text in
    order. Verify any prefix independently before using it. stream_status(status,
    usage) reports provider status once per attempt, before final validation.
    On failure ReaderError.stream_status and .usage carry the same values.
    "uncertain" or {} means to keep the hold. Never resubmit automatically.
    """
    stream = None
    try:
        if stream_piece is not None or stream_status is not None:
            if (transport != "api" or model != SOL or not callable(stream_piece)
                    or stream_status is not None and not callable(stream_status)):
                raise ReaderError("invalid-input")
            stream = _Stream(stream_piece, stream_status)
        if (isinstance(images, (str, bytes, Path)) or type(saved_project) is not bool
                or (saved_project and transport != "api")):
            raise ReaderError("invalid-input")
        paths = tuple(Path(p) for p in images)
        if (transport not in ("cli", "api") or model not in (SOL, LUNA)
                or type(prompt) is not str or not prompt.strip() or len(prompt.encode()) > _MAX_BODY
                or type(timeout) not in (int, float) or not 0 < timeout <= 3600
                or type(max_output_tokens) is not int or not 0 < max_output_tokens <= 32000
                or not isinstance(schema, dict) or schema.get("type") != "object"
                or len(paths) > 25 or (paths and model != LUNA)
                or any(p.is_symlink() or not p.is_file() for p in paths)):
            raise ReaderError("invalid-input")
        Draft202012Validator.check_schema(schema)
        if transport == "api":
            result, usage = _api(model, prompt, schema, paths, timeout, max_output_tokens,
                                 reserve, saved_project, stream)
        else:
            if sol.MODEL != SOL:
                raise ReaderError("changed-cli-route")
            for path in paths:
                _jpeg(path)
            usage = {}
            result = sol._run_codex(prompt, schema, paths, model=model, usage=usage, timeout=timeout)
        if (any(type(usage.get(k)) is not int or usage[k] < 0 for k in ("input_tokens", "output_tokens"))
                or type(usage.get("cached_input_tokens", 0)) is not int
                or not 0 <= usage.get("cached_input_tokens", 0) <= usage["input_tokens"]):
            raise ReaderError("invalid-usage")
        # No network retrieval, even if a schema contains a remote reference.
        if not Draft202012Validator(schema, registry=Registry()).is_valid(result):
            raise ReaderError("invalid-output")
        return result, usage
    except Exception as exc:
        # Remote bodies, file names, credentials, model text and subprocess
        # diagnostics must not escape through exception messages.
        error = exc if isinstance(exc, ReaderError) else ReaderError("reader-failed")
        if stream and stream.submitted:
            error.stream_status, error.usage = stream.status, dict(stream.usage)
        raise error from None
