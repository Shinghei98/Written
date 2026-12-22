"""Validate claims against the one global observation inventory."""
from __future__ import annotations

DISCOVERY_POLICY = "global-investigation-v4"

_CLAIM_KEYS = {"label", "kind", "confidence", "reason", "ids"}
_KINDS = ("interest", "experience", "pattern")
_CONFIDENCE = ("supported", "tentative")


def validate_claims(rows: list[dict], evidence: list[dict]) -> list[dict]:
    """Validate the response shape and exact citation membership for this call."""
    if not isinstance(rows, list):
        raise ValueError("Claims must be a JSON array")
    if not isinstance(evidence, list):
        raise ValueError("Evidence must be an array")
    evidence_ids = set()
    for card in evidence:
        if not isinstance(card, dict) or not isinstance(card.get("id"), str) or not card["id"].strip():
            raise ValueError("Evidence cards must have nonempty string IDs")
        if card["id"] in evidence_ids:
            raise ValueError("Evidence card IDs must be unique")
        evidence_ids.add(card["id"])

    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.keys() != _CLAIM_KEYS:
            raise ValueError(f"Claim {index} has invalid fields")
        for field in ("label", "reason"):
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"Claim {index} requires a nonempty {field}")
        if row["kind"] not in _KINDS or row["confidence"] not in _CONFIDENCE:
            raise ValueError(f"Claim {index} has an invalid kind or confidence")
        ids = row["ids"]
        if not isinstance(ids, list) or not ids or not all(isinstance(value, str) for value in ids):
            raise ValueError(f"Claim {index} requires a nonempty array of string IDs")
        if len(set(ids)) != len(ids) or not evidence_ids.issuperset(ids):
            raise ValueError(f"Claim {index} cites a duplicate or unavailable evidence ID")
    return rows
