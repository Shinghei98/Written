"""How selective is this observation for this exact proposition?

These are ordinal starting judgments, not measured likelihoods. No names,
subject lists, previous answers or upstream confidence enter the decision.
"""
from ..model_v0.scoring import _weight


ROLES = ("diagnostic", "targeted", "indirect", "context", "against")
FACTOR = {"diagnostic": 1.35, "targeted": 1., "indirect": .55, "context": 0., "against": 0.}
_CANCEL = {"cancelled entry", "canceled entry", "declined invitation"}
_PLANS = {"scheduled entry", "scheduled flight leg", "scheduled flight journey",
          "scheduled", "booking recorded", "booked", "future plan", "recurring calendar series"}
_ACCESS = _PLANS | {"ordered", "order line", "game in library"}
_SUMMARIES = {"top artist", "top track", "top album", "library artist", "listening summary"}
_EXPOSURE = {"watched", "listened to", "recently played", "played", "viewed", "play time"}


def scope(tier, motive, value, *, relationship, signal=None):
    """What survives the immediate task? Card utility (value) cannot erase evidence."""
    if (tier == "descriptor" or signal == "none" or motive in ("necessity", "duty", "incidental")
            or relationship == "interest" and motive == "experience"):
        return "incidental"
    if tier == "subordinate" or motive == "circumstance":
        return "detail"
    return "standalone"


def _action(record):
    return record["action"].casefold().replace("_", " ")


def cancelled(action):
    return action.casefold().replace("_", " ") in _CANCEL


def decision_id(record):
    """Aggregate summaries have no independent decision identity."""
    return None if _action(record) in _SUMMARIES else record["event"]


def _structural(record, kind, relationship, action):
    """For pre-annotation records use only recorded actions and target types.

    Subject linkage comes from the existing citation. Do not recreate missing
    contextual judgments from the old conclusion, explanation or confidence.
    """
    a = _action(record)
    if relationship == "experience":
        if a in {"played", "watched", "read", "visited", "attended", "participated",
                 "tried", "listened to"} and a == action.replace("_", " "):
            return "diagnostic"
        if (a in {"course progress", "logged activity"} and action == "tried"
                or a == "recently played" and action == "listened_to"):
            return "diagnostic"
        if a in _PLANS or a in {"camera capture", "ordered", "order line", "game in library"}:
            return "targeted"
        return "indirect"
    if relationship != "interest":
        return "indirect"
    if kind in {"person", "group"} and a in {"followed artist", "followed", "following"}:
        return "diagnostic"
    if a in {"subscribed", "searched", "explicit like", "bookmarks", "playlist addition",
             "liked video", "saved to list", "likes", "active course", "course progress"}:
        return "targeted"
    if a == "booking recorded" or (
            a in {"ordered", "order line"} and kind in {"work", "activity", "event"}):
        return "targeted"
    if a in {"saved track", "saved album", "top track"} and kind == "work":
        return "targeted"
    if a in {"top artist", "library artist"} and kind in {"person", "group"}:
        return "targeted"
    return "indirect"


def roles_for(records, kind, relationship, action="", *, readings=None):
    """Bind roles to the exact observations without deciding the proposition.

    A missing contextual review and a review citing no support are different.
    An event can contain both a canceled commitment and a copied listing.
    Cancellation applies to that action, not to unrelated preferences.
    """
    records = list(records)
    if readings is not None and (not isinstance(readings, dict)
            or readings.keys() != {r["id"] for r in records}
            or any(v not in ROLES for v in readings.values())):
        raise ValueError("Evidence roles must cover exactly the direct citations")
    roles = {}
    for r in records:
        key = r["id"]
        role = (readings[key] if readings is not None else
                _structural(r, kind, relationship, action))
        if cancelled(r["action"]):
            role = "against" if relationship == "experience" else "context"
        elif _weight(r) <= 0 or r["action"] == "Unverified AI interpretation":
            role = "context"
        elif role == "diagnostic" and _action(r) in _SUMMARIES:
            role = "targeted"
        roles[key] = role
    opposed = {r["event"] for r in records if roles[r["id"]] == "against"}
    for r in records:
        if opposed and roles[r["id"]] != "against" and (
            r["event"] in opposed or (_action(r) in _PLANS and (None in opposed or not r["event"]))
        ):
            roles[r["id"]] = "context"
    return roles


def evaluate(records, kind, relationship, action="", *, readings=None, dimensions=None,
             scope="standalone", survives=None):
    """One evidence judgment for policy, scoring and replay, independent of delivery."""
    records = list(records)
    roles = roles_for(records, kind, relationship, action, readings=readings)
    return evaluate_roles(records, relationship, roles, dimensions=dimensions, scope=scope,
                          survives=survives, contextual=readings is not None)


def verdict(roles, scope):
    """Cold start is a support check. Strength never settles or silences a claim."""
    return "ask" if scope == "standalone" and any(FACTOR[r] for r in roles.values()) else "insufficient"


def evaluate_roles(records, relationship, roles, *, dimensions=None, scope="standalone",
                   survives=None, contextual=True):
    """Describe uncertainty independently of the decision to ask."""
    if scope not in ("standalone", "detail", "incidental"):
        raise ValueError("Unknown personal relevance")
    if survives is not None and type(survives) is not bool:
        raise ValueError("Invalid alternative explanation assessment")
    opposed = "against" in roles.values()

    # Count independent decisions, not rows, aliases, or unknown event IDs.
    positive = [r for r in records if FACTOR[roles[r["id"]]]]
    # A chart and its component tracks may summarize the same behavior.
    # A chart can nominate a question but never supplies independent choices.
    decisions = [r for r in positive if _action(r) not in _SUMMARIES]
    events = {r["event"] for r in decisions if r["event"]}
    targeted = [r for r in positive if roles[r["id"]] in ("diagnostic", "targeted")]
    choices = {r["event"] for r in targeted if decision_id(r)}
    d = dimensions or {}
    independent = len(events) > 1 and d.get("independence") != "low"
    diverse = len({_action(r) for r in decisions if r["event"]}) > 1
    preparation_only = relationship == "experience" and positive and all(
        _action(r) in _ACCESS for r in positive)
    passive = relationship == "interest" and all(_action(r) in _EXPOSURE for r in decisions)
    if scope != "standalone":
        strength, rule = "weak", "task_or_incidental" if scope == "incidental" else "supporting_detail"
    elif not positive:
        strength, rule = "weak", "no_positive_evidence"
    elif d.get("specificity") == "low":
        strength, rule = "weak", "low_specificity"
    # Different playback labels alone do not show a choice of subject.
    elif not targeted and (passive or not (independent and diverse)):
        strength, rule = "weak", "incidental_or_repeated_exposure"
    elif opposed or d.get("rival") == "high" or survives is False:
        strength, rule = "moderate", "competing_explanation"
    elif preparation_only:
        strength, rule = "moderate", "completion_unobserved"
    elif not decisions or (passive and "diagnostic" not in roles.values()):
        strength, rule = "moderate", "exposure_is_not_choice"
    elif "diagnostic" in roles.values():
        strength, rule = "strong", "distinctive_action"
    elif independent and len(choices) > 1:
        strength, rule = "strong", "converging_choices"
    else:
        strength, rule = "moderate", "plausible_alternative"
    decision = verdict(roles, scope)
    outcome = "exclude" if scope == "incidental" else "internal" if decision == "insufficient" else decision
    return dict(verdict=decision, outcome=outcome, rule=rule, roles=roles, strength=strength, scope=scope,
                method="contextual" if contextual else "action_only")
