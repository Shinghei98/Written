"""Pure delivery rules for an ordered, private draft question list."""
from copy import deepcopy


def gate_label(question, positions):
    """One shared description for the workbook and the offline card review."""
    if question.get("requires_any_yes"):
        return "If yes to " + " or ".join(f"#{positions[k]}" for k in question["requires_any_yes"])
    if question.get("requires_yes"):
        return f"If yes to #{positions[question['requires_yes']]}"
    return "Opening"


def _parents(question, seen):
    """An artist may be reachable through more than one earlier genre."""
    parent = question.get("requires_yes")
    artist = question.get("category") == "artist"
    if "requires_any_yes" in question:
        parents = question["requires_any_yes"]
        if not artist or parent is not None or not isinstance(parents, list) or not parents:
            raise ValueError("requires_any_yes must be the only gate on an artist and list genres")
    else:
        parents = [] if parent is None else [parent]
    # Checking order also rules out cycles, including self-references.
    if any(not isinstance(p, str) or p not in seen for p in parents):
        raise ValueError("Each gate must name an earlier question")
    if artist and (len(set(parents)) != len(parents) or any(seen[p] != "genre" for p in parents)):
        raise ValueError("Artist gates must name distinct genres")
    return parents


def _check_group(question):
    if "auto_verify_ids" not in question:
        return
    if question.get("category") != "artist" or question.get("artist_type") != "group":
        raise ValueError("Only artist groups can link member details")
    details = question["auto_verify_ids"]
    if not isinstance(details, list) or any(
            not isinstance(k, str) or not k.strip() or k in question.get("claim_ids", ())
            for k in details):
        raise ValueError("auto_verify_ids must list nonempty detail claim IDs")


def _reachable(questions, answers):
    """Only reachable answers can open another gate, even with stale answers."""
    seen = {}
    yes = set()
    for question in questions:
        key = question.get("id")
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("Question IDs must be unique, nonempty strings")
        parents = _parents(question, seen)
        _check_group(question)
        seen[key] = question.get("category")
        if parents and yes.isdisjoint(parents):
            continue
        answer = answers.get(key)
        if answer == "yes":
            yes.add(key)
        elif answer not in (None, "no", "neutral"):
            raise ValueError("Expected yes, no or neutral")
        yield question, answer


def visible_questions(questions, answers):
    """Return independent copies of unanswered questions whose gates are open."""
    return [deepcopy(q) for q, answer in _reachable(questions, answers) if answer is None]


def linked_details(questions, answers):
    """Read old detail references as context. No parent can answer a different claim."""
    rows = []
    seen = set()
    for question, answer in _reachable(questions, answers):
        if answer != "yes":
            continue
        details = question.get("inherit_ids", [])
        if not isinstance(details, list):
            raise ValueError("inherit_ids must be a list")
        for detail in details + question.get("auto_verify_ids", []):
            if not isinstance(detail, str) or not detail.strip() or detail in seen and detail in details:
                raise ValueError("Ambiguous detail reference")
            if detail not in seen:
                rows.append(dict(claim_id=detail, parent_question_id=question["id"],
                                 status="linked_tentative"))
                seen.add(detail)
    return rows
