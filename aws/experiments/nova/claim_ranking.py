"""Rank a fresh set of admissible anchors after each answer.

The caller simulates Yes and No on the same claim graph. This module compares
those outcomes without changing that graph or treating a forecast as testimony.
Scores are bounded scheduling heuristics, not calibrated probabilities.
"""
from __future__ import annotations

from copy import deepcopy
from math import fsum, log, log2


_RELATIONS = {"experience", "habit", "interest", "following", "preference", "aspiration"}
# Resolving a proposition is worth more than moving its inferred support.
# Opening an avenue of inquiry changes the interview, without settling a fact.
_VALUE = {
    "confirmed": 1.0, "denied": 1.0, "unsupported": 0.75,
    "strengthened": 2 / 3, "weakened": 2 / 3, "contested": 0.5,
    "opened": 0.5, "closed": 0.5, "unchanged": 0.0,
}


def _check(condition):
    if not condition:
        raise ValueError("Invalid claim ranking input")


def _text(value):
    return type(value) is str and bool(value.strip())


def _support(item):
    _check(type(item.get("importance")) is int and 1 <= item["importance"] <= 5)
    units = item.get("units")
    _check(isinstance(units, list) and all(map(_text, units)))
    return frozenset(units)


def _uncertainty(p):
    if p is None:
        # Expected binary entropy under a uniform prior on the Yes probability.
        return 0.5, 1 / (2 * log(2))
    _check(type(p) in (float, int) and 0 <= p <= 1)
    return p, -fsum(v * log2(v) for v in (p, 1 - p) if v)


def _effects(links, units, p):
    """Cap each claim once and each supporting decision at its strongest share.

    A claim supported by k units allocates 1/k of its impact to each. A stack
    of inferences about one underlying event earns at most one event's credit.
    Missing lineage falls back to the anchor's units or one shared bucket.
    """
    _check(isinstance(links, list))
    seen, strongest = {}, {}
    for link in links:
        _check(isinstance(link, dict) and _text(link.get("claim")))
        support = _support(link) or units or {None}
        yes, no = link.get("yes"), link.get("no")
        _check(_text(yes) and _text(no) and yes in _VALUE and no in _VALUE)
        effect = (support, link["importance"], yes, no)
        target = link["claim"]
        if target in seen:
            _check(seen[target] == effect)
            continue
        seen[target] = effect
        if yes == no:
            continue
        weight = link["importance"] * (p * _VALUE[yes] + (1 - p) * _VALUE[no])
        for unit in support:
            strongest[unit] = max(strongest.get(unit, 0), weight / len(support))
    return fsum(strongest.values()), len(strongest)


def rank(options, *, first: bool, prior_subject: str | None = None) -> list[dict]:
    """Return scored copies in descending priority, breaking ties by stable ID.

    Include only distinct, unresolved targets other than the direct proposition
    in links. Each link uses the target's full canonical evidence units. Forecasts
    use a [0, 1] scale. Eligibility, answer gates and turn limits are upstream.
    This returns every candidate, including those with zero scheduling value.
    """
    _check(type(first) is bool and (prior_subject is None or _text(prior_subject)))
    seen, ranked = set(), []
    for item in options:
        _check(isinstance(item, dict) and _text(item.get("id")) and item["id"] not in seen)
        seen.add(item["id"])
        _check(_text(item.get("question")) and _text(item.get("subject")))
        _check(item.get("kind") in ("verify", "assumption"))
        _check(_text(item.get("relation")) and item["relation"] in _RELATIONS)
        _check(type(item.get("continuity")) is bool)
        units = _support(item)
        p, entropy = _uncertainty(item.get("p"))
        gain, coverage = _effects(item.get("links"), units, p)
        importance = item["importance"]
        verify = item["kind"] == "verify"
        # Favor meaningful personal verification over context for its own
        # sake. Multiple independent consequences can reverse this ordering.
        direct = importance if verify else importance / 2
        if first and verify:
            direct *= 1.2
        cap = 2 * importance
        downstream = cap * gain / (cap + gain)
        follow = (not first and verify and item["continuity"]
                  and item["subject"] == prior_subject)
        multiplier = 1.5 if follow else 1.0
        score = entropy * (direct + downstream) * multiplier
        parts = dict(direct=direct, downstream=downstream, uncertainty=entropy,
                     multiplier=multiplier, linked_units=coverage)
        ranked.append(dict(deepcopy(item), score=score, components=parts))
    return sorted(ranked, key=lambda item: (-item["score"], item["id"]))
