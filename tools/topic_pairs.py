"""Paired topic questions for a study. Only independently supported topics qualify."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import re

import conditional_questions as delivery


VERSION = "topic-pairs-v1"
LEVELS = ("parent", "child")


def _digest(*values):
    return sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def arrange(cards, participant):
    """Choose one direct child per root before looking at any answers.

    Hash assignment keeps each person's order reproducible across retries.
    Only move the selected child. All other prerequisites retain their order.
    """
    delivery.visible_questions(cards, {})
    topics = {q["id"]: q for q in cards if q["category"] == "topic"
              and q["intent"] == "concept_preference" and not q.get("skip_if_yes")}
    choices = defaultdict(list)
    for q in topics.values():
        parent = topics.get(q.get("requires_yes"))
        if parent and not parent.get("requires_yes"):
            choices[parent["id"]].append(q)
    selected = {p: min(children, key=lambda q: _digest(VERSION, str(participant), p, q["id"]))
                for p, children in choices.items()}
    moved = {q["id"] for q in selected.values()}
    result = []
    for q in cards:
        parent = q["id"]
        if parent in moved:
            continue
        if parent not in selected:
            result.append(q)
            continue
        child = dict(selected[parent])
        del child["requires_yes"]
        first = LEVELS[int(_digest(VERSION, str(participant), parent, "order"), 16) % 2]
        pair = dict(version=VERSION, parent=parent, child=child["id"], first=first)
        group = [dict(q, topic_pair=pair), dict(child, topic_pair=pair)]
        result.extend(group if first == "parent" else reversed(group))
    delivery.visible_questions(result, {})
    return result


def level(card):
    """Validate a single receipt. A second answer is never a prerequisite."""
    if "topic_pair" not in card:
        return None
    pair = card["topic_pair"]
    category = card["family"] if card["category"] == "testflight" else card["category"]
    if (category != "topic" or card["intent"] != "concept_preference"
            or any(card.get(k) for k in ("requires_yes", "requires_any_yes", "skip_if_yes"))
            or not isinstance(pair, dict) or set(pair) != {"version","parent","child","first"}
            or pair["version"] != VERSION or pair["first"] not in LEVELS
            or any(not re.fullmatch(r"Q[0-9a-f]{24}", str(pair[k])) for k in LEVELS)
            or pair["parent"] == pair["child"] or card["id"] not in (pair["parent"], pair["child"])):
        raise ValueError("Invalid topic pair")
    return "parent" if pair["parent"] == card["id"] else "child"


def outcomes(labels):
    """Count actual paired answers in one delivery, separately from partial labels."""
    groups = defaultdict(dict)
    for row in labels:
        card = row["card"]
        side = level(card)
        if side:
            key = (row["participant"], card.get("pair_delivery", row["receipt"]),
                   _digest(card["topic_pair"]))
            groups[key][side] = row["response"]
    counts = Counter()
    for votes in groups.values():
        if len(votes) < 2:
            counts["partial"] += 1
        elif "neutral" in votes.values():
            counts["neutral"] += 1
        elif votes["parent"] == votes["child"]:
            counts["both" if votes["parent"] == "yes" else "neither"] += 1
        else:
            counts["only_parent" if votes["parent"] == "yes" else "only_child"] += 1
    return dict(counts)
