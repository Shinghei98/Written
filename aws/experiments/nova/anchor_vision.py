"""Optional per-image Luna observations for a local Sol interview.

The host owns consent, input preparation, private receipt storage and expiry.
Process one ordered batch at a time. Combine observed indexes before screening
to preserve ties across batches. No automatic sends, persistence or retries.
"""
from copy import deepcopy
from hashlib import sha256
import hmac
from pathlib import Path
from tempfile import TemporaryDirectory

from anchor_reader import LUNA, _jpeg
import direct_claims
import incremental_sol
import prepare_internal_recall as prep
import run_sol_analysis as sol
import sol_wire
import sol_observations as screen
from portfolio_review import check, digest
from sol_discovery import _check_card
from written_ontology.sol_pipeline import _json


def _sign(secret, purpose, data):
    check(type(secret) is bytes and len(secret) >= 16, "owner secret required")
    return hmac.digest(secret, _json(["anchor-vision-1", purpose, data]).encode(), "sha256").hex()


def _validate(card, scan):
    check(card["source"] == "photos" and card.get("photo") is True and card["context"] == "")
    check(card["action"] == prep.ACTIONS.get(scan["kind"]) and card["action"] in prep.ACTIONS.values())
    check(not {"claim", "caption", "answer", "scan", "extraction", "hypothesis", "inference"}.intersection(card))
    check(scan["ocr"] is None or (type(scan["ocr"]) is list and all(type(v) is str for v in scan["ocr"])))


def _verified(approve):
    check(callable(approve) and approve() is True, "image approval required")


def observe(cards, scans, paths, *, secret, approve, reader=None, receipt=None):
    """Return (private observed index, authenticated receipt, fresh usage).

    Supply the exact approved batch, ID-keyed scans and image paths, an
    owner-scoped secret and a live authorization check. For a new request,
    inject a reader such as partial(anchor_reader.call, transport="cli").
    A supplied receipt must validate. A bad receipt never triggers a new call.
    """
    _verified(approve)
    check(type(secret) is bytes and len(secret) >= 16, "owner secret required")
    cards, scans = deepcopy(list(cards)), deepcopy(scans)
    sol.validate_claims([], cards)
    index = {c["id"]: c for c in cards}
    check(1 <= len(cards) <= 25 and index.keys() == paths.keys() == scans.keys())
    check(sol.observation_model() == LUNA, "unexpected image model")
    for key, card in index.items():
        _validate(card, scans[key])

    # Only private copies of the verified bytes go to the transport. Original
    # names, location metadata and the owner's image IDs stay out of the prompt.
    with TemporaryDirectory(prefix="anchor-vision-") as folder:
        files = []
        for i, key in enumerate(index, 1):
            path = Path(folder) / f"{i}.jpg"
            path.write_bytes(_jpeg(Path(paths[key])))
            files.append(path)
        job = incremental_sol.visual_job(cards, scans, files)
        check(job.model == LUNA, "unexpected image model")
        request, prompt = sol._request_key(job)
        binding = [request, cards, scans]
        usage = {}
        _verified(approve)
        if receipt is None:
            check(callable(reader), "explicit reader required")
            packet = sol_wire.prepare(prompt, job.schema)
            reply, usage = reader(packet.prompt, packet.schema, model=LUNA, images=job.images)
            check(sol._request_key(job)[0] == request, "changed visual request")
            raw = sol_wire.expand(packet.schema, reply)
        else:
            check(isinstance(receipt, dict) and set(receipt) == {"request", "response", "mac"}
                  and receipt["request"] == request, "invalid receipt")
            raw = deepcopy(receipt["response"])
            tag = _sign(secret, "receipt", [binding, raw])
            check(hmac.compare_digest(tag, receipt["mac"]), "invalid receipt")
        result = sol._validate(job, raw)
        direct_claims.bind(job, result, dict(request=request, response_sha256=digest(raw)))
        notes = {k: dict(result["extraction"], observation=v) for k, v in result["observations"].items()}
        observed = sol.recall.observe(index, notes, scans)
        for card in observed.values():
            card["visual_mac"] = _sign(secret, "row", card)
        saved = dict(request=request, response=raw, mac=_sign(secret, "receipt", [binding, raw]))
        _verified(approve)
        return observed, saved, usage


def screened_cards(observed, *, secret, permit):
    """Project permitted observation text without the OCR or metadata fields.

    The host rechecks consent and supplies permit(row, "observation", text).
    Use the full set of rows across batches. One image may belong to multiple
    occurrences. A duplicate frame cannot create a second independent event.
    """
    frames = []
    for key, original in observed.items():
        row = dict(original)
        tag = row.pop("visual_mac")
        check(row["id"] == key and hmac.compare_digest(_sign(secret, "row", row), tag),
              "changed observation")
        row.update(date=None, event=row.get("event") or digest(["frame", key]))
        frames.append(row)
    groups = screen.filters.components(frames)
    cards = []
    for row in frames:
        note = screen._value(row["context"])
        if note == "unresolved" or not screen._plain(note):
            continue
        card = screen._card(row, dict(context="Unverified visual observation · " + note))
        if not screen._plain(card["context"]) or permit(dict(card), "observation", note) is not True:
            continue
        card["event"] = groups["photos", row["id"]]
        _check_card(card)
        cards.append(card)
    return cards
