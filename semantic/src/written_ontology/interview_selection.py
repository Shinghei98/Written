"""Rank reviewed interview cards in memory. Only an explicit answer opens a branch.

The caller owns consent, evidence review, wording and canonical topics. Inputs p,
links.yes and links.no are percentages. A link estimates P(other claim | answer).
Links only influence the schedule. They never answer a question or update a claim.

Scores are uncalibrated ranking utilities. Direct value is binary entropy times
personal importance, with 12.5% more per doubling of independent observations
(up to 50%). Estimated information about other claims can add at most half
the direct value. Opening a branch can add at most a quarter, looking just
one question ahead. Open with verification if available, then favor conversational
continuity and variety. No source or topic has a fixed priority.
"""
from __future__ import annotations

from collections import defaultdict
from math import fsum, log, log2
from unicodedata import category


_KINDS = ("verify", "current", "depth", "specificity", "attribution", "consolidate",
          "extend", "social", "aspiration")
_FIELDS = {"id", "question", "topic", "kind", "parent", "when", "p", "importance",
           "coverage", "sources", "links"}


def _check(valid):
    if not valid:
        raise ValueError("Invalid interview selection input")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _prompt(card):
    text = "".join(c for c in card["question"].casefold() if not category(c).startswith("P"))
    return " ".join(text.split())


def _graph(cards, limit):
    _check(type(limit) is int and limit >= 0 and isinstance(cards, list))
    deck, children = {}, defaultdict(list)
    for card in cards:
        _check(isinstance(card, dict) and _FIELDS <= card.keys())
        key, parent = card["id"], card["parent"]
        _check(_text(key) and key not in deck and _text(card["question"]) and _text(card["topic"]))
        _check(card["kind"] in _KINDS and type(card["p"]) is int and 1 <= card["p"] <= 99)
        _check(type(card["importance"]) is int and 1 <= card["importance"] <= 5)
        _check(type(card["coverage"]) is int and card["coverage"] > 0)
        _check(isinstance(card["sources"], list) and card["sources"] and all(map(_text, card["sources"])))
        _check((parent is None and card["when"] is None)
               or (_text(parent) and card["when"] in ("yes", "no")))
        _check(card["kind"] != "current" or parent is not None or (
            isinstance(card.get("prior_gate"), dict) and card["prior_gate"].get("answer") in ("yes", "favourite")))
        deck[key] = card
        children[parent].append(key)

    # Every parent chain must reach a root. This also rejects disconnected
    # cycles and missing parents, even beyond the display horizon.
    pending = children[None].copy()
    reached = 0
    while pending:
        reached += 1
        key = pending.pop()
        pending.extend(children.get(key, ()))
    _check(reached == len(deck))

    # Links are one-hop estimates. Forward and reciprocal links are legal.
    for key, card in deck.items():
        seen = {key}
        _check(isinstance(card["links"], list))
        for link in card["links"]:
            _check(isinstance(link, dict) and {"claim", "yes", "no"} <= link.keys())
            target = link["claim"]
            _check(_text(target) and target in deck and target not in seen)
            _check(all(type(link[a]) is int and 0 <= link[a] <= 100 for a in ("yes", "no")))
            seen.add(target)
    return deck, children


def _ready(card, votes):
    return card["parent"] is None or votes.get(card["parent"]) == card["when"]


def _history(deck, answers):
    _check(isinstance(answers, dict))
    votes, shown = {}, set()
    for key, vote in answers.items():
        _check(key in deck and vote in ("yes", "no", "skip", "favourite"))
        card = deck[key]
        _check(_ready(card, votes) and _prompt(card) not in shown)
        votes[key] = "yes" if vote == "favourite" else vote
        shown.add(_prompt(card))
    return votes


def _entropy(p):
    if p <= 0 or p >= 1:
        return 0.0
    return -p * log2(p) - (1 - p) * log2(1 - p)


def _effect(p, link):
    # Use the same two conditional estimates to derive the marginal.
    # Inconsistent priors by themselves cannot manufacture information.
    yes, no = link["yes"] / 100, link["no"] / 100
    before = _entropy(p * yes + (1 - p) * no)
    hy, hn = _entropy(yes), _entropy(no)
    return max(0.0, before - p * hy - (1 - p) * hn), before, hy, hn


def _remaining(deck, votes):
    # Only the strongest estimated overlap counts. Even a perfect forecast
    # leaves a quarter of the value of asking the owner directly.
    remaining = dict.fromkeys(deck, 1.0)
    for key, vote in votes.items():
        if vote == "skip":
            continue
        for link in deck[key]["links"]:
            _, before, hy, hn = _effect(deck[key]["p"] / 100, link)
            if before > 0:
                residual = (hy if vote == "yes" else hn) / before
                target = link["claim"]
                remaining[target] = min(remaining[target], 0.25 + 0.75 * residual)
    return remaining


def _rank(deck, children, votes, limit):
    if len(votes) >= limit:
        return {}
    prompts = {k: _prompt(c) for k, c in deck.items()}
    shown = {prompts[k] for k in votes}
    open_ids = [k for k, c in deck.items() if k not in votes and _ready(c, votes)
                and prompts[k] not in shown]
    # A skipped card stays unanswered. No later card earns credit for explaining it.
    targets = set(open_ids)
    if not votes:
        open_ids = [k for k in open_ids if deck[k]["kind"] == "verify"] or open_ids
    remaining = _remaining(deck, votes)
    weight = {k: c["importance"] * (1 + min(log2(c["coverage"]), 4) / 8) * remaining[k]
              for k, c in deck.items()}
    # With no individual probability estimate, integrate entropy over a
    # uniform prior. A missing forecast should not score as maximum certainty
    # that a question will split people evenly.
    direct = {k: weight[k] * (_entropy(c["p"] / 100) if c.get("estimated", True)
                             else 1 / (2 * log(2))) for k, c in deck.items()}

    topics = {deck[k]["topic"] for k in votes}
    facets = {(deck[k]["topic"], deck[k]["kind"]) for k in votes}
    sources = {s for k in votes for s in deck[k]["sources"]}
    last = next(reversed(votes), None)
    ranked = {}
    for key in open_ids:
        card = deck[key]
        p, value = card["p"] / 100, direct[key]
        # Count each related topic and aim once. Exclude closed branches
        # and resolved targets. Saturation limits speculative fan-out.
        effects = {}
        for link in card["links"]:
            target = link["claim"]
            if target in targets and prompts[target] != prompts[key]:
                facet = deck[target]["topic"], deck[target]["kind"]
                gain = min(direct[target], weight[target] * _effect(p, link)[0])
                effects[facet] = max(effects.get(facet, 0), gain)
        downstream = fsum(effects.values())
        score = value * (1 + 0.5 * downstream / (value + downstream))
        # Only the staged synthesis supplies the number of independently
        # grounded modalities. It changes priority, never truth or p.
        if card.get("modalities", 1) > 1:
            score *= 1.25

        if len(votes) + 1 < limit:
            best = {"yes": 0.0, "no": 0.0}
            for child in children.get(key, ()):
                prompt = prompts[child]
                if prompt not in shown and prompt != prompts[key]:
                    branch = deck[child]["when"]
                    best[branch] = max(best[branch], direct[child])
            score += 0.25 * min(value, p * best["yes"] + (1 - p) * best["no"])

        # A skip uses one slot and counts toward variety, never evidence.
        if (card["topic"], card["kind"]) in facets:
            score *= 0.4
        elif last is not None and card["parent"] == last:
            # Finish checking whether a verified past activity is current.
            # A weak follow-up can still lose to a more informative opening.
            score *= 1.75 if card["kind"] == "current" else 1.25
        elif card["topic"] in topics:
            score *= 0.75
        if (last is None or card["parent"] != last) and sources.issuperset(card["sources"]):
            score *= 0.9
        ranked[key] = round(score, 10)
    return ranked


def scores(cards: list[dict], answers: dict[str, str], *, limit=8) -> dict[str, float]:
    """Return current utilities in reviewed order. Reject inconsistent histories."""
    deck, children = _graph(cards, limit)
    return _rank(deck, children, _history(deck, answers), limit)


def choose(cards: list[dict], answers: dict[str, str], *, limit=8) -> str | None:
    """Recompute after each tap. Ties preserve the supplied card order."""
    ranked = scores(cards, answers, limit=limit)
    return max(ranked, key=ranked.get, default=None)


def tree(cards: list[dict], *, limit=3) -> dict | None:
    """Return only IDs and transitions for a source review. Favourite follows yes."""
    _check(type(limit) is int and 0 <= limit <= 3)
    deck, children = _graph(cards, limit)

    def visit(votes):
        ranked = _rank(deck, children, votes, limit)
        if not ranked:
            return None
        key = max(ranked, key=ranked.get)
        return {"id": key, **{a: visit({**votes, key: a}) for a in ("yes", "no", "skip")}}

    return visit({})
