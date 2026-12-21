"""Verify a frozen claim inventory and compute canonical digests."""
from __future__ import annotations
from hashlib import sha256
import concept_replay as cr
from written_ontology.sol_pipeline import _json


def digest(data):
    return sha256(_json(data).encode()).hexdigest()


def frozen(path):
    # Only read the signed claim artifact. The previous deck and its reviews
    # are deliberately outside this boundary.
    seal = cr.recall.load(path/"freeze.json")
    artifact = path/"3-ranked.json"
    if cr.recall.sha(artifact) != seal["artifacts"][artifact.name]:
        raise ValueError("Changed frozen claim file")
    rows = cr.recall.load(artifact)
    if (len(rows) != seal["ranked"] or len({r["id"] for r in rows}) != len(rows)
            or any(r["rank"] != n or not r["ids"] for n, r in enumerate(rows, 1))):
        raise ValueError("Invalid signed claim inventory")
    return rows, seal["input"]
