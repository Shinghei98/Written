"""Read existing sealed Sol reports or seal a new participant's assigned packets."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from ..normalize import parse_semicolon_kv

_CLAIM_FIELDS = ("kind", "label", "reason", "confidence", "ids")
_KINDS = ("interest", "experience", "pattern")
_CONFIDENCE = ("supported", "tentative")


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def read(path: Path, expected=None):
    raw = path.read_bytes()
    if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Digest mismatch for {path.name}")
    return json.loads(raw.decode("utf-8-sig"))


def checked_id(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 180:
        raise ValueError("Missing or invalid record ID")
    return value


def _extra(item):
    """Some connectors serialize the same lifecycle fields as key=value pairs."""
    extra = item.get("extra")
    if isinstance(extra, str):
        return parse_semicolon_kv(extra)
    if isinstance(extra, dict):
        return {k: str(v) for k, v in extra.items() if v is not None}
    return {}


def _active(item):
    """Reject both connection-level and observation-level exclusions."""
    if not isinstance(item, dict) or not _eligible(item) or not _eligible(_extra(item)):
        raise ValueError("Ineligible observation or connection")


def _eligible(record):
    blocked = {
        "synthetic",
        "fixture",
        "excluded",
        "revoked",
        "inactive",
        "removed",
        "deleted",
        "disconnected",
        "withdrawn",
        "simulated",
        "mock",
        "reference",
        "self_report",
    }
    return not (
        record.get("lifecycle_state", "active") != "active"
        or "removed_by_user" in record
        or any(
            record.get(k)
            for k in (
                "removed_at",
                "revoked_at",
                "excluded_at",
                "disconnected_at",
                "withdrawn_at",
            )
        )
        or any(
            str(record.get(k, "")).strip().lower() not in ("0", "", "false", "none")
            for k in (
                "synthetic",
                "is_synthetic",
                # These fields also occur as flags. Reject malformed values
                # even when they are falsey as Python objects.
                "removed_at",
                "revoked_at",
                "excluded_at",
                "deleted",
                "deleted_at",
                "excluded",
                "is_excluded",
                "revoked",
                "removed",
            )
        )
        or any(
            str(record.get(k, "true")).strip().lower() != "true"
            for k in ("active", "is_active", "eligible")
        )
        or any(
            str(record.get(k, "")).strip().lower() in blocked
            for k in (
                "origin",
                "status",
                "connection_status",
                "provenance",
                "basis",
            )
        )
        or any(
            str(record.get(k, "")).strip().lower() in {"1", "true", "yes"}
            for k in (
                "marked_removed",
                "markedRemoved",
                "is_deleted",
                "is_revoked",
                "is_removed",
                "exclude_from_profile",
            )
        )
    )


def _claims(rows):
    return [{k: c[k] for k in _CLAIM_FIELDS} for c in rows]


def validate_claims(rows: list[dict], evidence: list[dict]) -> list[dict]:
    """Check a reader response against only the evidence in its own input."""
    # A malformed JSON payload is a validation error for the reader contract.
    if not isinstance(rows, list):
        raise ValueError("Claims must be a JSON array")  # noqa: TRY004
    if not isinstance(evidence, list):
        raise ValueError("Evidence must be an array")  # noqa: TRY004
    evidence_ids = set()
    for card in evidence:
        key = card.get("id") if isinstance(card, dict) else None
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Evidence cards must have nonempty string IDs")
        if key in evidence_ids:
            raise ValueError("Evidence card IDs must be unique")
        evidence_ids.add(key)

    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.keys() != set(_CLAIM_FIELDS):
            raise ValueError(f"Claim {index} has invalid fields")
        for field in ("label", "reason"):
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"Claim {index} requires a nonempty {field}")
        if row["kind"] not in _KINDS or row["confidence"] not in _CONFIDENCE:
            raise ValueError(f"Claim {index} has an invalid kind or confidence")
        ids = row["ids"]
        if (
            not isinstance(ids, list)
            or not ids
            or not all(isinstance(value, str) for value in ids)
        ):
            raise ValueError(f"Claim {index} requires a nonempty array of string IDs")
        if len(set(ids)) != len(ids) or not evidence_ids.issuperset(ids):
            raise ValueError(
                f"Claim {index} cites a duplicate or unavailable evidence ID"
            )
    return rows


def check_report(report):
    date.fromisoformat(report["snapshot"][:10])
    if not report["model"] or not report["evidence"] or not report["claims"]:
        raise ValueError("Missing inference or evidence")
    active = set()
    for connection in report.get("connections", []):
        _active(connection)
        active.add(checked_id(connection["source"]))
    index = {}
    stable = {}
    for card in report["evidence"]:
        _active(card)
        for key in ("source", "action", "stable_id"):
            checked_id(card[key])
        if card["source"].casefold() in {
            "user",
            "reference",
            "self_report",
            "feedback",
        } or ("connections" in report and card["source"] not in active):
            raise ValueError("Evidence from an unconnected source or held-out answers")
        signature = tuple(card.get(k) for k in ("action", "event", "context", "date"))
        identifier = (card["source"], card["stable_id"])
        if stable.setdefault(identifier, signature) != signature:
            raise ValueError("Conflicting versions of one source record")
        if not isinstance(card["context"], str) or not card["context"].strip():
            raise ValueError("Missing permitted evidence context")
        if card.get("event") is not None:
            checked_id(card["event"])
        if card.get("date") and len(card["date"]) >= 10:
            date.fromisoformat(card["date"][:10])
        index[checked_id(card["id"])] = card
    validate_claims(_claims(report["claims"]), report["evidence"])
    seen = set()
    for claim in report["claims"]:
        key = checked_id(claim["id"])
        if key in seen or key.startswith("U-"):
            raise ValueError("Invalid or repeated claim ID")
        seen.add(key)
        sources = sorted({index[i]["source"] for i in claim["ids"]})
        if "sources" in claim and sources != sorted(claim["sources"]):
            raise ValueError("Claim sources differ from citations")
        claim["sources"] = sources
    return index


def _check_packets(report, index, assignments):
    """Membership is specific to the reader call, even when another call saw the card."""
    if not report.get("connections") or any(
        connection.get("active") is not True for connection in report["connections"]
    ):
        raise ValueError("Supply the eligible source connections used for this run")
    called = set()
    assigned = set()
    for call in assignments:
        ids = call["evidence_ids"]
        if (
            not isinstance(ids, list)
            or not ids
            or set(ids) - index.keys()
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Invalid reader assignment")
        assigned.update(ids)
        key = checked_id(call["packet_id"])
        if key in called:
            raise ValueError("Reader ID reused")
        called.add(key)
        rows = [c for c in report["claims"] if c["packet_id"] == key]
        validate_claims(_claims(rows), [index[i] for i in ids])
    if any(c["packet_id"] not in called for c in report["claims"]):
        raise ValueError("Unassigned reader")
    # Rarity uses the full input inventory. Unseen records must never change it.
    if assigned != index.keys():
        raise ValueError("Evidence outside the reader assignments")


def freeze(source: Path, destination: Path):
    """Local entry point for independent reader outputs. Never accepts participant answers."""
    feed = read(source)
    if set(feed) - {
        "model",
        "snapshot",
        "evidence",
        "packets",
        "coverage",
        "connections",
        "versions",
    }:
        raise ValueError(
            "Expected only pre-review observations and assigned reader outputs"
        )
    packets = feed.pop("packets")
    claims, assignments = [], []
    for job in packets:
        if set(job) != {"packet_id", "evidence_ids", "claims"}:
            raise ValueError("Unexpected reader response fields")
        validate_claims(
            job["claims"],
            [e for e in feed["evidence"] if e["id"] in job["evidence_ids"]],
        )
        assignments.append({k: job[k] for k in ("packet_id", "evidence_ids")})
        for row in job["claims"]:
            claims.append(
                dict(row, packet_id=job["packet_id"], id=f"C{len(claims) + 1:04d}")
            )
    feed["claims"] = claims
    index = check_report(feed)
    _check_packets(feed, index, assignments)
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, value in [
        ("predictions", feed),
        (
            "freeze",
            {
                "prediction_sha256": digest(feed),
                "assignments": assignments,
                "model": feed["model"],
                "schema": "written-call-manifest-v1",
            },
        ),
    ]:
        file = destination / (name + ".json")
        file.write_text(encode(value), encoding="utf-8")
        file.chmod(0o400)


def load_frozen(folder: Path):
    seal = read(folder / "freeze.json")
    trace = {}
    if "prediction_sha256" in seal:
        key, filename = "prediction_sha256", "predictions.json"
    else:
        key, filename = "report_sha256", "profile.json"
    checksum = seal[key]
    report = read(folder / filename, checksum)
    index = check_report(report)
    if report["model"] != seal["model"] or report.get("blind") is False:
        raise ValueError("Unexpected model or non-blind run")
    if seal.get("schema") == "written-call-manifest-v1":
        _check_packets(report, index, seal["assignments"])
        validation = "reader packet"
    elif seal.get("audit_sha256"):
        audit = read(folder / "audit.json", seal["audit_sha256"])
        trace = audit["trace"]
        origins = {}
        for proposal in trace.values():
            validate_claims(_claims([proposal["original"]]), report["evidence"])
            if proposal.get("final_id"):
                origins.setdefault(proposal["final_id"], set()).update(
                    proposal["original"]["ids"]
                )
        if any(set(c["ids"]) - origins.get(c["id"], set()) for c in report["claims"]):
            raise ValueError("Final citation missing from proposal trail")
        validation = "historical report and proposal trail"
    elif seal.get("blind") is True and seal.get("source_seal") and seal.get("stages"):
        validation = "historical report only"
    else:
        raise ValueError("No recognized packet manifest or historical run seal")
    return (
        report,
        trace,
        {"input_sha256": checksum, "validation": validation, "seal": seal},
    )
