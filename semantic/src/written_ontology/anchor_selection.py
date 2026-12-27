"""Choose optional questions by estimated gain on *other* uncertain claims.

The caller owns the evidence checks, independent card eligibility and claim
deduplication. Only those IDs enter this private plan. Sol estimates likelihoods
for scheduling only. No tap updates a related claim or becomes a citation.
"""
from __future__ import annotations

from math import log2
import re


MAX_QUESTIONS = 128
MAX_TARGETS = 256
MAX_LINKS = 16
MIN_GAIN = 150  # weighted millibits. A pilot tuning parameter, not a confidence cutoff.
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_ANSWERS = ("yes", "favourite", "no", "skip")


def _check(condition):
    if not condition:
        raise ValueError("Invalid anchor selection input")


def _identifier(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _percent(value):
    _check(type(value) is int and 0 <= value <= 100)
    return value / 100


def _entropy(p):
    if p <= 0 or p >= 1:
        return 0.0
    return -p * log2(p) - (1 - p) * log2(1 - p)


def _edge(claim, weight, p, yes, no):
    # p = P(yes), yes and no are P(target true | that answer). Derive the
    # marginal from both branches so even a contradictory answer has value.
    before = _entropy(p * yes + (1 - p) * no)
    hy, hn = _entropy(yes), _entropy(no)
    gain = round(weight * 1000 * (before - p * hy - (1 - p) * hn))
    if gain <= 0:
        return None

    # A surprising answer can leave *more* uncertainty. Don't suppress
    # follow-ups on that branch, or treat the target as having been resolved.
    def reduction(after):
        return max(0, round(1000 * (1 - after / before)))

    return dict(claim=claim, gain=gain, yes=reduction(hy), no=reduction(hn))


def build_plan(question_ids: list[str], weights: dict[str, int], estimates: list[dict]) -> dict:
    """Bind Sol's percent estimates to an ordered, reviewed menu, failing closed.

    Each estimate is {id, p, links: [{claim, yes, no}]}. The caller assigns
    each distinct grounded target a significance weight of 1, 2 or 3.
    """
    _check(isinstance(question_ids, (tuple, list)) and len(question_ids) <= MAX_QUESTIONS
           and all(_identifier(q) for q in question_ids) and len(set(question_ids)) == len(question_ids))
    _check(isinstance(weights, dict) and len(weights) <= MAX_TARGETS
           and all(_identifier(c) and type(w) is int and 1 <= w <= 3 for c, w in weights.items()))
    _check(type(estimates) is list and len(estimates) <= len(question_ids))
    plan = {qid: [] for qid in question_ids}
    seen = set()
    for row in estimates:
        _check(type(row) is dict and row.keys() == {"id", "p", "links"})
        qid = row["id"]
        _check(_identifier(qid) and qid in plan and qid not in seen)
        seen.add(qid)
        p = _percent(row["p"])
        links = row["links"]
        _check(type(links) is list and len(links) <= MAX_LINKS)
        targets = set()
        for link in links:
            _check(type(link) is dict and link.keys() == {"claim", "yes", "no"})
            claim = link["claim"]
            _check(_identifier(claim) and claim in weights and claim != qid and claim not in targets)
            targets.add(claim)
            edge = _edge(claim, weights[claim], p, _percent(link["yes"]), _percent(link["no"]))
            if edge:
                plan[qid].append(edge)
    return plan


def _best(plan, answers):
    # Prefer the largest estimated reduction per target. Adding reductions
    # would count correlated observations repeatedly. Skip uses a display
    # slot but supplies no evidence. Favourite is a single affirmative tap.
    covered = {}
    for qid, answer in answers.items():
        if answer == "skip":
            continue
        covered[qid] = 1000
        for edge in plan[qid]:
            if answer == "shortlist":
                reduction = max(edge["yes"], edge["no"])
            else:
                reduction = edge["no" if answer == "no" else "yes"]
            target = edge["claim"]
            covered[target] = max(covered.get(target, 0), reduction)

    best, score = None, MIN_GAIN * 1000 - 1
    for qid, links in plan.items():
        if qid in answers:
            continue
        remaining = sum(e["gain"] * (1000 - covered.get(e["claim"], 0)) for e in links)
        # If the previous answer already clarified this very question,
        # its original estimates also overstate the remaining value.
        remaining = remaining * (1000 - covered.get(qid, 0)) // 1000
        if remaining > score:  # Preserve reviewed order on ties.
            best, score = qid, remaining
    return best


def choose(plan: dict, answers: dict[str, str], *, limit=3) -> str | None:
    """Re-evaluate an in-memory build_plan result after the latest tap."""
    _check(type(limit) is int and 0 <= limit <= MAX_QUESTIONS)
    _check(isinstance(answers, dict) and all(q in plan and a in _ANSWERS for q, a in answers.items()))
    return _best(plan, answers) if len(answers) < limit else None


def shortlist(plan: dict, limit=8) -> list[str]:
    """Order a fixed global menu conservatively, discounting both possible overlaps."""
    _check(type(limit) is int and 0 <= limit <= MAX_QUESTIONS)
    selected = {}
    for _ in range(limit):
        qid = _best(plan, selected)
        if qid is None:
            break
        selected[qid] = "shortlist"
    return list(selected)


def tree(plan: dict, limit=3) -> dict | None:
    """Private per-source transitions. Serve only the current card. Favourite follows yes."""
    _check(type(limit) is int and 0 <= limit <= 3)

    def visit(answers):
        qid = choose(plan, answers, limit=limit)
        if qid is None:
            return None
        return {"id": qid, **{a: visit({**answers, qid: a}) for a in ("yes", "no", "skip")}}

    return visit({})
