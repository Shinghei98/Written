"""Operator-only photo ingestion. No model calls or private reads at import.

Supply only approved, prepared JPEGs and approved OCR. Authorize the exact
owner, Batch.binding(owner), and mode. Reserve each new request durably before
sending. Save each receipt privately in record(), even for unresolved frames.
The caller controls expiry and deletion. Only the returned rows go to bundle().

Opt-in live probe from the repository root (one generated image, no file input):
../work/private-sol/venv/bin/python -IB aws/private_sol/vision.py --submit-synthetic-swatch --profile saved
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import hmac
from pathlib import Path
from typing import Callable

if __name__ == "__main__":
    import sys
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root / folder) for folder in (
        ".", "tools", "semantic/src", "aws/campus", "aws/campus/inference",
        "aws/campus/profile", "aws/experiments/nova",
    )]

import anchor_reader
import anchor_vision
from portfolio_review import check, digest


@dataclass(frozen=True)
class Batch:
    cards: list[dict]
    scans: dict
    paths: dict
    mode: str
    receipt: dict | None

    def binding(self, owner):
        # JPEG bytes must match image_sha256 on each ordered card. Local path
        # names are intentionally absent. Mode is a separate authorization.
        return digest(["private-vision-v1", owner, anchor_reader.LUNA, self.cards, self.scans])


@dataclass(frozen=True)
class Parallel:
    """Live-job controls shared by all submissions in a single window."""
    workers: int
    active: Callable
    abort: Callable


@dataclass(frozen=True)
class Submission:
    saved_project: bool
    timeout: int
    max_output_tokens: int
    reserve: Callable
    record: Callable
    parallel: Parallel | None = None


def ingest(batches, *, owner, secret, authorize, permit, submission):
    """Return screened rows only. A replay never falls back to an API call.

    authorize(owner, binding, mode) must check the live grant on every call.
    permit(owner, binding, row, field, text) controls individual disclosures.
    Fresh submissions require reserve(owner, binding, **counts) and
    record(owner, binding, receipt, usage) callbacks that explicitly return True.
    Use submission=None for entirely offline replay.
    """
    check(type(owner) is str and bool(owner.strip()) and type(secret) is bytes and len(secret) >= 16)
    check(callable(authorize) and callable(permit))
    key = hmac.digest(secret, b"private-vision-v1\0" + owner.encode(), "sha256")
    batches = deepcopy(list(batches))
    check(batches)
    plans, bindings = [], {}
    for batch in batches:
        check(isinstance(batch, Batch) and 1 <= len(batch.cards) <= 25)
        check((batch.mode == "submit" and batch.receipt is None) or
              (batch.mode == "replay" and isinstance(batch.receipt, dict)))
        stamp = batch.binding(owner)
        ids = {card["id"] for card in batch.cards}
        check(len(ids) == len(batch.cards) and ids == batch.scans.keys() == batch.paths.keys())
        check(ids.isdisjoint(bindings), "duplicate frame identifier")
        bindings.update(dict.fromkeys(ids, stamp))
        plans.append((batch, stamp))

    fresh = any(batch.mode == "submit" for batch in batches)
    if fresh:
        check(isinstance(submission, Submission) and callable(submission.reserve)
              and callable(submission.record) and type(submission.saved_project) is bool)
        if submission.parallel is not None:
            p = submission.parallel
            check(isinstance(p, Parallel) and p.workers == 4 and callable(p.active) and callable(p.abort))
    else:
        check(submission is None, "replay must be offline")

    def approved(batch, stamp):
        return authorize(owner, stamp, batch.mode) is True

    def verify_all():
        check(all(approved(batch, stamp) for batch, stamp in plans), "image approval required")

    def observe(batch, stamp):
        def reserve(**counts):
            return (approved(batch, stamp) and counts["model"] == anchor_reader.LUNA
                    and counts["image_count"] == len(batch.cards)
                    and submission.reserve(owner, stamp, **counts) is True
                    and approved(batch, stamp)
                    and (submission.parallel is None or submission.parallel.active() is True))

        def read(prompt, schema, *, model, images):
            check(model == anchor_reader.LUNA and len(images) == len(batch.cards))
            return anchor_reader.call(
                prompt, schema, model=model, images=images, transport="api", reserve=reserve,
                saved_project=submission.saved_project, timeout=submission.timeout,
                max_output_tokens=submission.max_output_tokens,
            )

        rows, receipt, usage = anchor_vision.observe(
            batch.cards, batch.scans, batch.paths, secret=key,
            approve=lambda: approved(batch, stamp), receipt=batch.receipt,
            reader=read if batch.mode == "submit" else None,
        )
        if batch.mode == "submit":
            check(submission.record(owner, stamp, receipt, usage) is True,
                  "receipt storage failed")
        return rows

    # Verify every supplied receipt before allowing even one new submission.
    verify_all()
    groups = {}
    pending = []
    for batch, stamp in plans:
        if batch.mode == "replay":
            groups[stamp] = observe(batch, stamp)
        else:
            pending.append((batch, stamp))
    if pending and submission.parallel is not None:
        window = submission.parallel

        def submit(plan):
            try:
                check(window.active() is True)
                return observe(*plan)
            except BaseException:
                # Signal immediately, even if an earlier batch is still reading.
                # Already-sent siblings may finish and settle, but never publish.
                window.abort()
                raise

        # map yields in input order. Join all outstanding calls before the
        # caller can remove the JPEGs or release the ticket on a failure.
        with ThreadPoolExecutor(max_workers=window.workers, thread_name_prefix="luna") as pool:
            for (_, stamp), result in zip(pending, pool.map(submit, pending), strict=True):
                groups[stamp] = result
        check(window.active() is True)
    else:
        for batch, stamp in pending:
            groups[stamp] = observe(batch, stamp)
    verify_all()
    rows = {k: v for _, stamp in plans for k, v in groups[stamp].items()}
    screened = anchor_vision.screened_cards(
        rows, secret=key,
        permit=lambda row, field, text: permit(owner, bindings[row["id"]], row, field, text),
    )
    verify_all()
    return screened


def synthetic_swatch(*, saved_project):
    """Single opt-in API observation and authenticated offline replay. Counts only."""
    from PIL import Image, ImageDraw
    from secrets import token_bytes
    from tempfile import TemporaryDirectory
    from uuid import uuid4
    from dataclasses import replace
    from prepare_internal_recall import ACTIONS

    owner, frame = uuid4().hex, uuid4().hex
    secret = token_bytes(32)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "swatch.jpg"
        image = Image.new("RGB", (160, 160), "white")
        ImageDraw.Draw(image).ellipse((16, 16, 144, 144), fill="blue")
        image.save(path, format="JPEG")
        card = dict(id=frame, source="photos", action=ACTIONS["captured"], context="", photo=True,
                    date=None, event=uuid4().hex, image_sha256=sha256(path.read_bytes()).hexdigest())
        batch = Batch([card], {frame: dict(kind="captured", ocr=None)}, {frame: path}, "submit", None)
        stamp = batch.binding(owner)
        saved = []
        reservations = []

        def reserve(who, binding, *, model, body_bytes, image_count, max_output_tokens):
            if (reservations or (who, binding) != (owner, stamp) or model != anchor_reader.LUNA
                    or image_count != 1 or not 0 < body_bytes <= 65536 or max_output_tokens != 1024):
                return False
            reservations.append(binding)
            return True

        def record(who, binding, receipt, usage):
            if (who, binding) != (owner, stamp) or reservations != [stamp] or saved:
                return False
            saved.append((receipt, usage))
            return True

        def approve(who, binding, mode):
            return (who, binding) == (owner, stamp) and mode in ("submit", "replay")

        def permit(who, binding, row, field, text):
            return (who, binding, row["id"], field) == (owner, stamp, frame, "observation")

        params = dict(owner=owner, secret=secret, authorize=approve, permit=permit)
        sent = ingest([batch], submission=Submission(saved_project, 90, 1024, reserve, record), **params)
        (receipt, usage), = saved
        replay = replace(batch, mode="replay", receipt=receipt)
        check(sent == ingest([replay], submission=None, **params), "replay mismatch")
        return dict(model=anchor_reader.LUNA, requests=len(reservations), images=1,
                    screened=len(sent), verified=True, usage=usage)


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--submit-synthetic-swatch", action="store_true", required=True)
    parser.add_argument("--profile", choices=("saved", "environment"), required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(synthetic_swatch(saved_project=args.profile == "saved")))
    except Exception:
        raise SystemExit("Luna swatch failed. No automatic retry.") from None
