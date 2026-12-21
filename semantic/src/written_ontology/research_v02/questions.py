"""Select private follow-ups after the blind predictions and review have been saved.

Signals describe reasons to ask a question. They never supply verdicts, edits,
ground-truth gaps, or training labels. Only the participant's explicit topic
lines are matched against the review. The narrative remains unparsed.
"""

import re
import unicodedata
from collections import defaultdict
from itertools import zip_longest

from ..model_v0.intake import digest


def _key(text):
    # Keep meaningful punctuation such as C++ and C# distinct.
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _prompt(flags, claim):
    if "corrected" in flags and claim:
        return (
            f"Written originally suggested “{claim['label']}” as an {claim['kind']}. "
            "What would you like us to understand about your correction?"
        )
    if "changed_answer" in flags:
        return "How would you explain the difference between your earlier answer and today’s?"
    if "reference_conflict" in flags:
        return "You mentioned this subject in your notes. How would you describe it in your own words?"
    if "rejected" in flags:
        return "What context, if any, would help us understand your answer?"
    if "added" in flags or "reference_only" in flags:
        return "What would you like us to know about this? Where, if anywhere, might it appear in your app history?"
    if "prior_topic" in flags:
        return "How would you describe this today? What, if anything, has changed since last time?"
    if "starred" in flags:
        return "What made you choose this as one of the things that represents you?"
    if "cross_source" in flags:
        return "How, if at all, do the activities in these records fit together?"
    if "single_event" in flags:
        return "What do you remember about this occasion, if anything? How does it relate to your life today?"
    return "What, if anything, does this represent in your life?"


def _queue(signals, limit):
    # Sample across reasons, so a long run of one kind of discrepancy cannot
    # crowd out every other question. Preserve the original order within each.
    reasons = (
        "changed_answer",
        "reference_conflict",
        "corrected",
        "rejected",
        "added",
        "reference_only",
        "starred_below_top",
        "prior_topic",
        "starred",
        "cross_source",
        "single_event",
        "tentative",
        "high_rank",
    )
    groups = {key: [] for key in reasons}
    for key, flags in signals.items():
        if "hidden" in flags or "skipped" in flags:
            continue
        for reason in reasons:
            if reason in flags:
                groups[reason].append(key)
                break
    return [key for layer in zip_longest(*groups.values()) for key in layer if key][
        :limit
    ]


def build_topics(review, states, context, previous=None, *, limit=12):
    """Build one participant's topic inventory and a bounded interview queue.

    The caller supplies only that participant's prior wave. Keep `signals`
    separate from the participant-facing packet. A reference-only ID is scoped
    to this review and never carries evidence or an inferred relationship.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("Expected a nonnegative interview limit")
    claims = {r["id"]: r for r in review["claims"]}
    evidence = {e["id"]: e for e in review["evidence"]}
    topics, signals = {}, {}
    labels, identities = defaultdict(list), defaultdict(list)

    for key in [*claims, *sorted(states.keys() - claims.keys())]:
        state = states[key]
        label, kind = state["label"], state["kind"]
        flags = signals[key] = []
        records = []
        if state["hidden"]:
            flags.append("hidden")
        if state["review"] == "skip":
            flags.append("skipped")
        if state["truth"] == "false":
            flags.append("rejected")
        if state["priority"]:
            flags.append("starred")
        if key not in claims:
            flags.append("added")
        elif state["origin"] == "model":
            claim = claims[key]
            records = [
                {
                    field: evidence[i].get(field)
                    for field in ("id", "source", "action", "date", "context")
                }
                for i in claim["ids"]
            ]
            if claim["rank"] <= 10:
                flags.append("high_rank")
            elif state["priority"]:
                flags.append("starred_below_top")
            features = claim["features"]
            if (
                features["independent_events"] == 1
                and not features["unknown_event_count"]
            ):
                flags.append("single_event")
            if features["source_families"] >= 2:
                flags.append("cross_source")
            if claim["confidence"] == "tentative":
                flags.append("tentative")
        if state["version"]:
            flags.append("corrected")
        topics[key] = {"id": key, "label": label, "kind": kind, "evidence": records}
        labels[_key(label)].append(key)
        identities[_key(label), kind].append(key)

    def reference(label, signal):
        norm = _key(label)
        key = (
            "R-"
            + digest([review["participant_id"], review["run_id"], signal, norm])[:24]
        )
        if key in topics:
            raise ValueError("Reference ID conflicts with existing topic")
        topics[key] = {"id": key, "label": label, "kind": "reference", "evidence": []}
        signals[key] = [signal]
        labels[norm].append(key)
        return key

    # A literal mention within an affirmed label is enough to avoid a second
    # question about the same words. Never treat it as semantic equivalence.
    lines = (context or {}).get("topics", "").splitlines()
    seen = set()
    for line in lines:
        text = _key(line)
        if not text or text in seen:
            continue
        seen.add(text)
        matches = labels.get(text)
        if matches:
            if len(matches) == 1:
                key = matches[0]
                signals[key].append("reference_match")
                if "rejected" in signals[key]:
                    signals[key].append("reference_conflict")
            continue
        if len(text) >= 4:
            pattern = re.compile(r"(?<![\w+#])" + re.escape(text) + r"(?![\w+#])")
            mentioned = [
                key
                for key, state in states.items()
                if state["truth"] == "true" and pattern.search(_key(state["label"]))
            ]
            if len(mentioned) == 1:
                if "reference_mention" not in signals[mentioned[0]]:
                    signals[mentioned[0]].append("reference_mention")
                continue
        reference(line.strip(), "reference_only")

    # Only explicit answers can establish an answer change. Unstarring or
    # failing to mention an activity in a later wave proves no loss of interest.
    earlier = defaultdict(list)
    for row in previous or []:
        if not row.get("hidden"):
            earlier[_key(row["label"]), row["kind"]].append(row)
    for identity, rows in earlier.items():
        if len(rows) != 1 or rows[0]["truth"] not in ("true", "false"):
            continue
        past = rows[0]
        current = identities.get(identity, [])
        if len(current) == 1:
            key = current[0]
            if past["truth"] == "true":
                signals[key].append("prior_topic")
            now = states[key]["truth"]
            if now in ("true", "false") and now != past["truth"]:
                signals[key].append("changed_answer")
        elif not current and past["truth"] == "true":
            same = labels.get(identity[0], [])
            if not same:
                reference(past["label"], "prior_topic")
            elif len(same) == 1 and "reference_only" in signals[same[0]]:
                signals[same[0]].append("prior_topic")

    for key, topic in topics.items():
        topic["prompt"] = _prompt(signals[key], claims.get(key))
    return {
        "topics": list(topics.values()),
        "queue": _queue(signals, limit),
        "signals": signals,
    }
