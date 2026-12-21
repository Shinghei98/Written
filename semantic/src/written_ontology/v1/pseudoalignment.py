"""Sparse, owner-local assignment of evidence to compatible explanations.

Shares are conditional on the supplied alternatives. They allocate evidence,
never estimate the probability that the owner would answer Yes.
"""
from collections import defaultdict
from math import expm1, fsum

from ..model_v0.scoring import _weight
from ..sol_screen import _track_fields
from . import diagnosticity
from .claims import alias_key, digest

VERSION = "written-pseudoalignment-1"


def _scope(claim):
    if claim["relationship"] == "interest":
        return "interest"
    if claim["relationship"] == "experience":
        if claim["action"] in {"watched", "attended", "listened_to", "read"}:
            return "passive"
        if claim["action"] in {"tried", "played", "participated", "visited", "lived_in"}:
            return "active"
    return None


def _fields(row):
    """Only parse known connector projections. Free text needs a reader."""
    if row["source"] not in {"apple_music", "music_library"}:
        return {}
    if row["action"] in {"Library track", "Recently played", "Playlist item", "Recently added"}:
        return _track_fields(row) or {}
    if row["action"] == "Explicit like":
        parts = row["context"].split(" · ")
        if len(parts) == 4 and parts[2:] == ["liked", "value=1"]:
            return {"artist": parts[1]}
    return {}


def _facets(fields):
    # A credit may refer to a group or several artists. Keep the literal credit
    # provisional until identity is established. Two roles can name one act.
    for field in ("artist", "composer"):
        name = fields.get(field, "").strip()
        if name and name != fields.get("album"):
            yield "credit", name, field
    genres = fields.get("genres") or fields.get("genre", "")
    for genre in genres.split("|"):
        if genre.strip() and genre.strip().casefold() != "music":
            yield "genre", genre.strip(), "genre"
            break


def _choices(rows, fields):
    """Collapse mirrored events and same-release batches for attribution only."""
    events = {k: diagnosticity.decision_id(r) for k, r in rows.items()}
    parent = {event: event for event in events.values() if event}

    def root(event):
        while event != parent[event]:
            parent[event] = parent[parent[event]]
            event = parent[event]
        return event

    batches = {}
    for key, track in fields.items():
        event = events[key]
        if not event or not track.get("album"):
            continue
        for field in ("added", "last_played"):
            if day := track.get(field):
                batch = (alias_key(track["album"]), field, day)
                a, b = root(event), root(batches.setdefault(batch, event))
                parent[max(a, b)] = min(a, b)
    return {key: root(event) if event else None for key, event in events.items()}


def _normalize(weights):
    total = fsum(weights.values())
    return {k: v / total for k, v in weights.items()}


def _assign(classes):
    """Iterate fractional assignments, holding out the focal decision each time.

    Each subject gets one unit of prior support. Independent credit increases
    that prior by 1-exp(-mass), the bounded support curve used by graph scoring.
    A repeated row, mirror or second path to a subject adds no further mass.
    """
    shares = [row["local"] for row in classes]
    for iteration in range(1, 101):
        votes = defaultdict(dict)
        for row, share in zip(classes, shares):
            if event := row["choice"]:
                for key, fraction in share.items():
                    weight = row["strength"][key] * fraction
                    votes[key][event] = max(weight, votes[key].get(event, 0.))
        totals = {key: fsum(by_event.values()) for key, by_event in votes.items()}
        updated = []
        delta = 0.
        for row, previous in zip(classes, shares):
            weights = {}
            for key, local in row["local"].items():
                other = totals.get(key, 0.) - votes[key].get(row["choice"], 0.)
                support = -expm1(-other)
                weights[key] = local * (1. + support)
            current = _normalize(weights)
            delta = max(delta, max(abs(current[k] - previous[k]) for k in current))
            updated.append(current)
        shares = updated
        if delta < 1e-9:
            for row, share in zip(classes, shares):
                row["assigned"] = share
            return iteration
    raise ArithmeticError("Evidence assignment did not converge")


def _compare_alternatives(targets, classes):
    """Identify provisional leads distinguished by other decisions.

    A field match alone cannot nominate a preference. Look for a change in
    alternatives and a unique lead after holding out the observation itself.
    A tie, or repeating the very same bundle, leaves attribution unresolved.
    """
    by_target = defaultdict(list)
    for group in classes:
        if group["choice"]:
            for key in group["roles"]:
                by_target[key].append(group)
    for key, target in targets.items():
        if target["origin"] != "metadata":
            continue
        groups = by_target[key]
        choices = {g["choice"] for g in groups}
        target["choices"] = len(choices)
        target["lead_ids"] = []
        if len(choices) < 2:
            continue
        # If another facet accompanies every occurrence, none of these
        # choices distinguishes this particular facet from that alternative.
        alternatives = defaultdict(set)
        for g in groups:
            alternatives[g["choice"]].update(g["roles"])
        common = set.intersection(*alternatives.values())
        if common != {key}:
            continue
        for group in groups:
            share = group["assigned"][key]
            best_other = max((p for k, p in group["assigned"].items() if k != key), default=0.)
            if share > max(group["local"][key], best_other) + 1e-9:
                target["lead_ids"].extend(group["ids"])


def align(observations, assessments, *, include_fields=True):
    """Map the complete prepared inventory before selecting any new questions.

    The caller supplies pooled, checked readings for one person's packet.
    Previous decisions, grades, question wording and answers are never inputs.
    """
    rows = {r["id"]: r for r in observations}
    if len(rows) != len(observations) or any(
            r.get(flag, False) is not False for r in observations for flag in ("hidden", "excluded", "revoked")):
        raise ValueError("Expected distinct eligible observations")
    if len({(r.get("owner"), r.get("synthetic")) for r in observations}) > 1:
        raise ValueError("Mixed owners or datasets")
    fields = {k: _fields(r) for k, r in rows.items()} if include_fields else {}
    choices = _choices(rows, fields)
    targets = {}
    references = defaultdict(set)
    reviewed_ids = {}
    matches = defaultdict(dict)
    for item in assessments:
        claim, grade = item["proposition"], item["pooled"]
        key = claim["key"]
        scope = _scope(claim)
        if not scope:
            continue
        if key in targets or not set(grade["roles"]) <= set(claim["ids"]) <= rows.keys():
            raise ValueError("Duplicate proposition or unbound reading")
        targets[key] = dict(term=claim["term"], scope=scope, origin="review", kind=claim["type"])
        reviewed_ids[key] = set(claim["ids"])
        if scope == "interest" and not claim.get("qualifier") and claim.get("status", "unknown") == "unknown":
            facet = {"concept": "genre", "person": "credit", "group": "credit"}.get(claim["type"])
            if facet:
                references[facet, alias_key(claim["term"])].add(key)
        for eid, role in grade["roles"].items():
            if diagnosticity.FACTOR[role]:
                matches[eid, scope][key] = role

    for eid in sorted(fields):
        if _weight(rows[eid]) <= 0:
            continue
        for kind, term, field in _facets(fields[eid]):
            identity = kind, alias_key(term)
            existing = references.get(identity)
            if existing:
                if len(existing) != 1:
                    continue
                key, = existing
                # An existing reading (including a missing grade) takes precedence.
                # Other rows may suggest this target without editing its receipt.
                if eid in reviewed_ids[key]:
                    continue
            else:
                key = "M" + digest(identity)[:16]
                targets.setdefault(key, dict(term=term, scope="interest", origin="metadata", kind=kind))
            targets[key].setdefault("fields", {}).setdefault(eid, []).append(field)
            matches[eid, "interest"][key] = "indirect"

    # Identical candidate sets and roles from one choice need one calculation.
    grouped = {}
    for (eid, scope), mapping in sorted(matches.items()):
        roles = tuple(sorted(mapping.items()))
        signature = (scope, choices[eid], roles)
        factors = {key: diagnosticity.FACTOR[role] for key, role in roles}
        if signature not in grouped:
            grouped[signature] = dict(scope=scope, choice=choices[eid], ids=[],
                                      roles=dict(roles), local=_normalize(factors), strength={})
        group = grouped[signature]
        group["ids"].append(eid)
        for key, factor in factors.items():
            group["strength"][key] = max(group["strength"].get(key, 0.), factor * _weight(rows[eid]))
    classes = list(grouped.values())
    iterations = _assign(classes) if classes else 0
    _compare_alternatives(targets, classes)
    return dict(version=VERSION, iterations=iterations, targets=targets, classes=classes)
