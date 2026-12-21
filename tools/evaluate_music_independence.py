"""Score frozen, blinded music rankings after all responses are in."""
from collections import Counter


def evaluate(orders, arms, answers):
    """Compare like-sized top lists. Never score an unanswered card as False."""
    top = {"baseline": set(), "revised": set()}
    pool = set()
    for group in orders.values():
        keys = set(group["baseline"])
        if (keys & pool or keys != set(group["revised"]) or not 0 < group["n"] <= len(keys)
                or any(len(group[arm]) != len(keys) for arm in top)):
            raise ValueError("Invalid or overlapping rankings")
        pool.update(keys)
        for arm in top:
            top[arm].update(group[arm][:group["n"]])
    a, b = top.values()
    explore = {key for key, arm in arms.items() if arm == "explore"}
    if (not a or not (a | b) <= (arms.keys() - explore) or not arms.keys() <= pool
            or Counter(arms.values()) != Counter(baseline=len(a), revised=len(b), explore=len(explore))
            or answers.keys() != arms.keys() or set(answers.values()) - {"yes", "no", "neutral"}):
        raise ValueError("Need a complete, matched round with valid labels")
    groups = dict(top, shared=a & b, baseline_only=a - b, revised_only=b - a,
                  explore=explore, extra=arms.keys() - a - b - explore, all=arms.keys())
    return {label: dict(Counter(answers[k] for k in keys)) for label, keys in groups.items()}
