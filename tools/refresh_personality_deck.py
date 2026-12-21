"""Read-only record inspection. No deck generation or publication."""
from __future__ import annotations

import json
from pathlib import Path

from personality_worker import check
from prepare_internal_recall import _bytes


def prior_exclusions(folder, digest):
    """Carry a correction forward only for the exact same frozen report."""
    saved = Path(folder)/"reviewed-deck.json"
    if not saved.exists():
        return set()
    deck = json.loads(_bytes(saved))
    check(deck["prediction_sha256"] == digest, "Previous review belongs to a different report")
    return set(deck.get("excluded_evidence_ids", ()))
