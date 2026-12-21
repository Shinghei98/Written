"""Offline experiment. Assess a typed claim on the evidence supplied to its reader.

The result is private. An ask candidate still needs Written's ordinary card policy,
answer history, source freshness checks and receipt before it can reach a deck.
"""
from dataclasses import asdict
from collections import defaultdict

from written_ontology.sol_contract import validate_claims
from written_ontology.v1 import catalogue, claim_regions
from written_ontology.v1.claim_merging import ClaimIdentityIndex, pooled_readings


def route(claim, evidence):
    """Replay adapter for old discovery replies that have no per-citation judgments."""
    validate_claims([claim], evidence)
    by_id = {row["id"]: row for row in evidence}
    cited = [by_id[key] for key in claim["ids"]]
    if any(row.get(flag) for row in cited for flag in ("excluded", "hidden", "revoked")):
        raise ValueError("Ineligible evidence")
    # An assistant's earlier interpretation cannot independently verify itself.
    # Keep the suggestion available for corroboration from later observations.
    if all(row["action"] == "Unverified AI interpretation" for row in cited):
        return dict(decision="local", reason="context_only")
    return dict(decision="review", reason="missing_contextual_judgment")


def subject_granularity(annotation):
    """Resolve only the scale supported by available subject metadata."""
    kind = annotation.get("type")
    term = annotation.get("term", "").casefold()
    if "granularity" in annotation:
        return annotation["granularity"]
    if kind in ("person", "group", "organization", "work", "place", "event", "character"):
        return "specific"
    if annotation.get("parent"):
        return "specific"
    roots = catalogue.ACTIVITY_PARENTS if kind == "activity" else catalogue.DOMAINS if kind == "concept" else ()
    if term and term in {s.casefold() for s in roots}:
        return "broad"
    return "unknown"


def assess(packet, response, *, cutoffs=None, store=None):
    """Validate each citation, pool equivalent propositions, then score the union."""
    from motivation_reader import validate

    rows = validate(packet, response)
    index = ClaimIdentityIndex(rows, store=store, owner=packet.owner)
    groups = defaultdict(list)
    for number, row in enumerate(rows):
        key, canonical, _ = index.resolve(row, occurrence=str(number))
        groups[key].append((canonical["term"], row))
    assessments = []
    for items in groups.values():
        term, first = items[0]
        members = [m for _, m in items]
        roles, conflicts = pooled_readings({r["id"]: r["role"] for r in m["evidence"]} for m in members)
        ids = list(dict.fromkeys(r["id"] for m in members for r in m["evidence"]))
        records = [asdict(row) for row in packet.cited(ids)]
        bases = {m["basis"] for m in members}
        scopes = {subject_granularity(m) for m in members}
        claim = dict(first, term=term, evidence=[{"id": k, "role": v} for k, v in roles.items()],
                     reason=" ".join(dict.fromkeys(m["reason"] for m in members)),
                     rival=" ".join(dict.fromkeys(m["rival"] for m in members if m["rival"])),
                     basis=first["basis"] if len(bases) == 1 else "inferred")
        public_relation = claim["relationship"] not in catalogue.INTERNAL
        judgment = claim_regions.decide_pool(
            records, readings=roles, kind=claim["type"], relationship=claim["relationship"],
            action=claim["action"], granularity=next(iter(scopes)) if len(scopes) == 1 else "unknown",
            can_infer=public_relation,
            can_ask=public_relation and claim["type"] != "character", cutoffs=cutoffs,
            rival="high" if claim["rival"] else "unknown")
        assessments.append(dict(claim=claim, outcome=judgment["decision"], rule=judgment["reason"],
                                **judgment, evidence_ids=ids, members=members, role_conflicts=conflicts,
                                fingerprint=packet.fingerprint))
    return assessments


def synthetic_packets():
    """Build the three public example packets without reading any personal data."""
    import json
    from pathlib import Path
    from written_ontology.v1 import Packet

    folder = Path(__file__).resolve().parents[1] / "semantic" / "tests" / "fixtures"
    cases = json.loads((folder / "motivation_trial.json").read_text())
    columns = ("id", "source", "action", "date", "context", "event")
    permitted = {"Calendar", "Conversation", "Photos", "Music", "Video"}
    for name, rows in cases.items():
        records = [dict(zip(columns, row, strict=True), owner="fixture", synthetic=True) for row in rows]
        yield name, Packet("fixture", "offline", records, allowed_sources=permitted, synthetic=True)


if __name__ == "__main__":
    import json
    from pathlib import Path

    folder = Path(__file__).resolve().parents[1] / "semantic" / "tests" / "fixtures"
    replies = json.loads((folder / "motivation_trial_replies.json").read_text())
    rejected = False
    for name, packet in synthetic_packets():
        try:
            results = assess(packet, replies[name])
        except ValueError as exc:
            print(json.dumps({"case": name, "rejected": str(exc)}))
            rejected = True
            continue
        print(json.dumps({"case": name, "assessments": results}, ensure_ascii=False))
    raise SystemExit(int(rejected))
