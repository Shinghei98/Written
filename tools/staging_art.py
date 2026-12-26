"""One synthetic ECS task. No database, queues, local profiles or persisted results."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from PIL import Image

import finish_origin_art as portable
import origin_art
from origin_art_worker import Illustrator
from pet_artist import PetArtist, _finish


_KEYS = {"pet": "WRITTEN_PET_API_KEY", "origin": "WRITTEN_ORIGIN_API_KEY"}
_SIZES = {"pet": (512, 512), "origin": portable.SIZE}
_FORBIDDEN = {"OPENAI_API_KEY", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY",
              "WRITTEN_DATABASE_URL", "WRITTEN_PET_DATABASE_URL", "WRITTEN_ORIGIN_DATABASE_URL"}


def _credentials(task: str, live: bool) -> str:
    # Never look up a key on disk or allow this process to poll a Supabase project.
    present = {key for key in _FORBIDDEN.union(_KEYS.values()) if os.environ.get(key)}
    expected = {_KEYS[task]} if live else set()
    if present != expected:
        raise ValueError("invalid-task-credentials")
    key = os.getenv(_KEYS[task], "").strip()
    if live and not key:
        raise ValueError("missing-key")
    return key


def _validate(task: str, png: bytes) -> None:
    if not 67 <= len(png) <= 1024 * 1024:
        raise ValueError("invalid-size")
    with Image.open(BytesIO(png), formats=["PNG"]) as check:
        if check.size != _SIZES[task] or check.mode != "RGBA" or check.n_frames != 1:
            raise ValueError("invalid-format")
        check.verify()
    with Image.open(BytesIO(png), formats=["PNG"]) as image:
        alpha = image.getchannel("A")
        if alpha.getextrema() != (0, 255):
            raise ValueError("invalid-alpha")
        box = alpha.getbbox()
        if task == "origin" and box != portable.PAPER:
            raise ValueError("invalid-print")
        if task == "pet" and (not box or min(box[:2]) <= 0 or max(box[2:]) >= 512):
            raise ValueError("invalid-cutout")


def _offline(task: str) -> bytes:
    """Exercise the actual finishing code without simulating a successful review."""
    if task == "pet":
        fixture = Image.new("RGBA", (1024, 1024))
        fixture.paste((101, 83, 58, 255), (256, 128, 768, 896))
        encoded = BytesIO()
        fixture.save(encoded, "PNG")
        sticker, preview = _finish(encoded.getvalue())
        with Image.open(BytesIO(preview)) as image:
            if image.size != (112, 112):
                raise ValueError("invalid-preview")
        return sticker

    library = origin_art.Editions()
    place = origin_art.Place("Tokyo", "JP")
    _, bundled = library.lookup(place)
    with TemporaryDirectory() as scratch, Image.open(BytesIO(bundled)) as original:
        panel = Path(scratch) / "panel.png"
        original.crop(portable.PRINT).save(panel)
        png = origin_art.finish(panel, place, library.reference, reviewed=True)
        with Image.open(BytesIO(png)) as finished:
            if finished.tobytes() != original.tobytes():
                raise ValueError("different-print")
        return png


class _Metered:
    """Bound only staging calls. Production prompt, review and finishing stay intact."""

    def __init__(self, key: str):
        super().__init__(key)
        self.calls = []

    def _post(self, path, payload, *args):
        if len(self.calls) >= 3:
            raise RuntimeError("request-limit")
        stage = self.stages[len(self.calls)]
        expected = self.image_path if stage == "paint" else "/v1/responses"
        if path != expected:
            raise RuntimeError("unexpected-stage")
        if path == "/v1/responses":
            payload = dict(payload, max_output_tokens=2048, store=False)
            if payload.get("tools"):
                payload["max_tool_calls"] = 2
        elif payload.get("n") != 1:
            raise RuntimeError("invalid-request")
        call = {"stage": stage}
        self.calls.append(call)
        start = monotonic()
        try:
            reply = super()._post(path, payload, *args)
        finally:
            call["ms"] = round(1000 * (monotonic() - start))
        usage = reply.get("usage") or {}
        for field in ("input_tokens", "output_tokens"):
            if type(usage.get(field)) is int:
                call[field] = usage[field]
        return reply


class _Pet(_Metered, PetArtist):
    stages = ("screen", "paint", "review")
    image_path = "/v1/images/generations"


class _Origin(_Metered, Illustrator):
    stages = ("discovery", "paint", "review")
    image_path = "/v1/images/edits"


def _live(task: str, key: str, report: dict) -> bytes:
    artist = _Pet(key) if task == "pet" else _Origin(key)
    report["calls"] = artist.calls
    if task == "pet":
        png = artist.render("Dog · Pembroke Welsh Corgi · Red and white", None, lambda: None)
    else:
        library = origin_art.Editions()
        place = origin_art.Place("St. Louis", "US")
        if library.lookup(place) is not None:
            raise RuntimeError("cached-city")
        _, png = artist.render(place, library.reference)
    if len(artist.calls) != 3:
        raise RuntimeError("incomplete-render")
    return png


def _timeout(*_):
    raise RuntimeError("time-limit")


def main(args: list[str]) -> int:
    if not args or args[0] not in _KEYS or args[1:] not in ([], ["--live"]):
        print("Usage: staging_art.py {pet|origin} [--live]", file=sys.stderr)
        return 2
    task, live = args[0], len(args) == 2
    start = monotonic()
    report = dict(task=task, mode="live" if live else "offline", status="failed", calls=[])
    os.umask(0o077)
    os.environ["WRITTEN_ORIGIN_FINISHER"] = "portable"
    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(660 if live else 60)
    try:
        key = _credentials(task, live)
        png = _live(task, key, report) if live else _offline(task)
        _validate(task, png)
        report.update(status="ok", bytes=len(png), size=_SIZES[task])
        return 0
    except Exception:
        # Neither exception text nor provider responses are safe in CloudWatch.
        return 1
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        report["elapsed_ms"] = round(1000 * (monotonic() - start))
        print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
