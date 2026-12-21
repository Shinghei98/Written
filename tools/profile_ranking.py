"""Private display order for already authorized, verified profile claims.

Support uses Written Model v0.1 action weights, month decay, tentative
discount and saturating family fusion. An episode votes once even across
connectors. With no known episode, one unknown can vote without proving
recurrence. All cited sources stay visible, including mirrors.

Display gives up to 70 points for support, 16 for reviewed distinctiveness
and 14 for independent families. Prior exposure reduces display priority
by up to 25% for the same area and 20% for the same families. These fixed
heuristics do not estimate probabilities or infer rarity from frequency.
"""

from collections import Counter
from datetime import date

from written_ontology.model_v0.release import WEIGHTS
from written_ontology.model_v0.scoring import _vote
from written_ontology.scoring import FusionEngine, ScoringConfig


PROFILE_RANKING_VERSION = "profile-ranking-v1"
_CONFIG = ScoringConfig(**WEIGHTS["fusion"])
_DISTINCTIVENESS = {"low": 0, "medium": 8, "high": 16}
_CONFIDENCE = {"supported": 1, "tentative": WEIGHTS["tentative_factor"]}


def _candidate(claim, index, snapshot):
    ids = claim["ids"]
    if not ids or len(set(ids)) != len(ids) or any(
        key not in index or index[key]["id"] != key for key in ids
    ):
        raise ValueError("Missing, duplicate or unavailable citation")

    best = {}
    sources = set()
    for key in sorted(ids):
        card = index[key]
        sources.add(card["source"])
        if card["action"] == "Unverified AI interpretation":
            continue
        # Use the start of a prepared date range, never the snapshot date.
        when = (card.get("date") or "").split(" to ", 1)[0]
        vote = _vote(dict(card, date=when), snapshot)
        event = card.get("event") or None
        if vote.raw_contribution and (
            event not in best or vote.raw_contribution > best[event].raw_contribution
        ):
            best[event] = vote
    unknown = best.pop(None, None)
    votes = list(best.values()) or ([unknown] if unknown else [])
    layout = {v.source: (v.evidence_channel, v.independence_group) for v in votes}
    engine = FusionEngine(_CONFIG, additional_source_layout=layout)
    fused = engine.score("private_draft", votes)
    families = tuple(s.independence_group for s in fused.source_breakdown)
    support = round(100 * fused.strength * _CONFIDENCE[claim["confidence"]], 2)
    row = dict(claim, support_score=support, event_count=len(best),
               source_count=len(families), sources=sorted(sources))
    base = 0.0
    if support:
        breadth = 1 - 1 / len(families)
        base = .70 * support + _DISTINCTIVENESS[claim["distinctiveness"]] + 14 * breadth
    return row, families, base


def _exposure(count):
    return count / (1 + count)


def rank_claims(claims: list[dict], index: dict[str, dict], at: str) -> list[dict]:
    """Keep original IDs and citations. Return all claims in stable, 1-based order."""
    if len({c["id"] for c in claims}) != len(claims):
        raise ValueError("Duplicate claim ID")
    snapshot = date.fromisoformat(at + "-01" if len(at) == 7 else at[:10])
    pool = [_candidate(c, index, snapshot) for c in claims]
    areas, seen = Counter(), Counter()
    ranked = []

    def priority(item):
        row, families, base = item
        area = _exposure(areas[row["area"]])
        family = sum(_exposure(seen[f]) for f in families) / max(1, len(families))
        score = round(base * (1 - .25 * area - .20 * family), 2)
        return -score, -row["support_score"], row["id"]

    while pool:
        best = min(pool, key=priority)
        pool.remove(best)
        row, families, _ = best
        ranked.append(dict(row, rank=len(ranked) + 1, score=-priority(best)[0]))
        areas[row["area"]] += 1
        seen.update(families)
    return ranked
