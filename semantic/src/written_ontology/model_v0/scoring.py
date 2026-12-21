"""Provisional, private ranking over one authorized snapshot of frozen claims.

The input boundary owns grants, citation validation and interpretation. Event
IDs are the preparer's independence proxies (sometimes a day or a work).
Neither score estimates a probability. No label, prior score, or reference
answer enters the calculation.
"""

from collections import Counter, defaultdict
from datetime import date
from statistics import fmean

from ..models import Evidence
from ..scoring import FusionEngine, ScoringConfig
from ..source_policy import SOURCE_LAYOUT
from .intake import digest
from .release import VERSION, WEIGHTS

_IMPORTANCE = WEIGHTS["importance"]
_RECENCY = WEIGHTS["recency"]
_FAMILIES = {
    "photos": "photos",
    "personal_photos": "photos",
    "profile_photos": "photos",
    "apple_photos": "photos",
    "library_images": "photos",
    "netflix": "video",
    "prime_video": "video",
    "crunchyroll": "video",
    "personal_youtube": "video",
    "personal_x": "twitter",
    "amazon": "retail",
    "chewy": "retail",
    "petco": "retail",
    "petsmart": "retail",
}


def _layout(source):
    family = (
        "calendar" if source.endswith("_calendar") else _FAMILIES.get(source, source)
    )
    return SOURCE_LAYOUT.get(source, (family, family))


def _age(value, at):
    """Month resolution avoids assigning a specific day to partial dates."""
    if not value:
        return None
    try:
        day = date.fromisoformat(value + "-01" if len(value) == 7 else value[:10])
    except ValueError:
        return None
    if day > at:
        return None
    return 12 * (at.year - day.year) + at.month - day.month


def _weight(card):
    source, action = card["source"], card["action"]
    if source == "spotify" and action in {"Playlist item", "playlist_item"}:
        # The shared policy excludes editorial items of unknown authorship.
        return 0
    return (
        WEIGHTS["source_actions"]
        .get(source, {})
        .get(action, WEIGHTS["display_actions"].get(action, WEIGHTS["default_action"]))
    )


def _vote(card, at):
    source = card["source"]
    channel, family = _layout(source)
    age = _age(card.get("date"), at)
    # Undated cards still have value. Future plans never count as fresh history.
    floor = _RECENCY["floor"]
    recency = (
        _RECENCY["unknown"]
        if age is None
        else (floor + (1 - floor) * 2 ** (-age / _RECENCY["half_life_months"]))
    )
    lineage = "event:" + card["event"] if card.get("event") else "unknown:" + family
    return Evidence(
        card["id"],
        "private_draft",
        source,
        channel,
        family,
        lineage,
        mapping_confidence=1.0,
        action_weight=_weight(card),
        source_quality=1.0,
        recency_weight=recency,
        recency_policy_version=VERSION,
        recency_rule_id="month_decay",
        recency_status="unknown_or_future" if age is None else "dated",
    )


def _select(cards, at):
    # One strongest action per event even across mirrored providers. Without
    # event IDs allow at most one fallback per otherwise unrepresented family.
    # All original IDs and weaker actions remain inspectable.
    best = {}
    for card in sorted(cards, key=lambda c: (c["stable_id"], c["id"])):
        vote = _vote(card, at)
        previous = best.get(vote.content_lineage)
        if vote.raw_contribution and (
            not previous or vote.raw_contribution > previous.raw_contribution
        ):
            best[vote.content_lineage] = vote
    known = {v.independence_group for k, v in best.items() if k.startswith("event:")}
    return [
        v
        for k, v in best.items()
        if k.startswith("event:") or v.independence_group not in known
    ]


def _context(card):
    return " ".join(card["context"].casefold().split())


def _score(claim, index, at, engine, family_events, action_events, context_events):
    cards = [index[i] for i in claim["ids"]]
    votes = _select(cards, at)
    fusion = engine.score("private_draft", votes)
    tentative = claim["confidence"] == "tentative"
    support = 100 * fusion.strength * (WEIGHTS["tentative_factor"] if tentative else 1)
    families = {v.independence_group for v in votes}
    counted = [index[v.observation_id] for v in votes]
    dated = [_age(c.get("date"), at) for c in counted]
    ages = [n for n in dated if n is not None]
    span = max(ages) - min(ages) if len(ages) >= 2 else None
    unknown = sum(not c.get("event") for c in cards)
    events = sum(bool(c.get("event")) for c in counted)
    contributions = []
    for source in sorted({c["source"] for c in cards}):
        local = [c for c in cards if c["source"] == source]
        selected = [v for v in votes if v.source == source]
        # Pre-fusion mass, after the shared per-lineage cap. The final score
        # saturates by family, so these weights are not score percentages.
        details = []
        for vote in selected:
            card = index[vote.observation_id]
            details.append(
                {
                    "id": card["id"],
                    "stable_id": card["stable_id"],
                    "event": card.get("event"),
                    "action": card["action"],
                    "action_weight": vote.action_weight,
                    "recency_weight": round(vote.recency_weight, 6),
                    "weight": round(
                        min(engine.config.per_lineage_cap, vote.raw_contribution), 6
                    ),
                }
            )
        contributions.append(
            {
                "source": source,
                "family": _layout(source)[1],
                "actions": sorted({c["action"] for c in local}),
                "event_count": sum(bool(v["event"]) for v in details),
                "unknown_event_count": sum(not c.get("event") for c in local),
                "counted_ids": [v["id"] for v in details],
                "votes": details,
                "weight": round(sum(v["weight"] for v in details), 6),
            }
        )

    # Within-person comparisons use only known events in the supplied packet.
    # Count each verb/context once per event. Exact context repetition is
    # descriptive only: literal matches cannot establish or disprove a theme.
    frequencies, contexts, shares = [], [], []
    for family in sorted(families):
        observed = family_events[family]
        known = [
            c for c in counted if c.get("event") and _layout(c["source"])[1] == family
        ]
        if known:
            shares.append(len(known) / len(observed))
        for card in known:
            if len(observed) >= _IMPORTANCE["rarity_min_events"]:
                frequencies.append(
                    len(action_events[family, card["action"]]) / len(observed)
                )
            if _context(card):
                contexts.append(len(context_events[family, _context(card)]))
    rarity = 1 - fmean(frequencies) if frequencies else None
    strongest = max((v.action_weight for v in votes), default=0)
    # Salience gives direct experiences room without requiring recurrence.
    # Unusual actions affect display importance only.
    experience = claim["kind"] == "experience" and bool(votes)
    importance = (
        _IMPORTANCE["support"] * support
        + _IMPORTANCE["strongest_action"] * strongest
        + _IMPORTANCE["experience"] * experience
        + _IMPORTANCE["action_rarity"] * (rarity or 0)
    )
    features = {
        "independent_events": events,
        "unknown_event_count": unknown,
        "source_count": len(contributions),
        "source_families": len(families),
        "action_types": len({c["action"] for c in cards}),
        "strongest_action_weight": strongest,
        "span_months": span,
        "months_since_latest": min(ages) if ages else None,
        "undated_or_future_votes": len(dated) - len(ages),
        "counted_votes": len(votes),
        "family_event_share": round(fmean(shares), 5) if shares else None,
        "action_rarity": round(rarity, 5) if rarity is not None else None,
        "mean_context_events": round(fmean(contexts), 3) if contexts else None,
        "fused_strength": fusion.strength,
    }
    explanation = (
        [
            (
                f"Counted {events} distinct {'event' if events == 1 else 'events'} and "
                f"{len(families)} source {'family' if len(families) == 1 else 'families'}."
            ),
            "Only the strongest action per event counts. Repetition within a family has diminishing weight.",
        ]
        if votes
        else ["No cited action carries positive weight for this ranking."]
    )
    if unknown:
        explanation.append(
            "Records without event IDs contribute at most once per otherwise unrepresented family."
        )
    if tentative:
        explanation.append(
            f"Tentative interpretation reduces support by {1 - WEIGHTS['tentative_factor']:.0%}."
        )
    if experience:
        # Preserve the wording in the first release's review packets.
        points = _IMPORTANCE["experience"]
        amount = "ten" if points == 10 else str(points)
        explanation.append(
            f"A recorded experience receives {amount} importance points even if it occurred once."
        )
    if rarity:
        explanation.append(
            f"Uncommon actions in this person's available records add {_IMPORTANCE['action_rarity'] * rarity:.1f} importance points."
        )
    return dict(
        claim,
        support_score=round(support, 2),
        importance_score=round(importance, 2),
        features=features,
        contributions=contributions,
        explanation=explanation,
    )


def score_candidates(
    claims: list[dict], evidence: list[dict], *, as_of: str
) -> list[dict]:
    """Rank already validated claims without changing their text, IDs or confidence."""
    at = date.fromisoformat(as_of)
    index = {card["id"]: card for card in evidence}
    if len(index) != len(evidence):
        raise ValueError("Ambiguous evidence IDs")
    layout = {c["source"]: _layout(c["source"]) for c in evidence}
    engine = FusionEngine(
        ScoringConfig(**WEIGHTS["fusion"]), additional_source_layout=layout
    )
    family_events, action_events, context_events = (defaultdict(set) for _ in range(3))
    for card in evidence:
        family = layout[card["source"]][1]
        if _weight(card) and (event := card.get("event")):
            family_events[family].add(event)
            action_events[family, card["action"]].add(event)
            context_events[family, _context(card)].add(event)

    pool = []
    for claim in claims:
        ids = claim["ids"]
        if not ids or len(set(ids)) != len(ids) or not index.keys() >= set(ids):
            raise ValueError("Missing, duplicate or unavailable citation")
        row = _score(
            claim, index, at, engine, family_events, action_events, context_events
        )
        families = {c["family"] for c in row["contributions"] if c["counted_ids"]}
        tie = digest(sorted(index[i]["stable_id"] for i in ids))
        pool.append((row, families, tie))

    # Discount repeated exposure in the display order only. Prefer a claim
    # bringing a new family. Bound the discount so weak signals
    # cannot displace much stronger ones solely through source novelty.
    seen, result = Counter(), []

    def display_factor(exposure):
        discount = WEIGHTS["max_display_discount"]
        return 1 - discount + discount / (1 + exposure)

    def priority(pair):
        row, families, tie = pair
        exposure = min((seen[f] for f in families), default=0)
        return -row["importance_score"] * display_factor(exposure), tie, row["id"]

    while pool:
        best = min(pool, key=priority)
        pool.remove(best)
        row, families, _ = best
        exposure = min((seen[f] for f in families), default=0)
        factor = display_factor(exposure)
        row["features"].update(
            family_exposure=exposure, display_factor=round(factor, 5)
        )
        if exposure:
            row["explanation"].append(
                f"Prior appearances of these source families reduced display priority by {1 - factor:.1%}."
            )
        seen.update(families)
        result.append(dict(row, rank=len(result) + 1))
    return result
