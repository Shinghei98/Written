"""Label-free attribution of already reviewed music evidence.

An action can be explained by the recording alone. Keep that alternative
internal. Only the caller's existing proposals can be ranked as questions.
"""
from collections import defaultdict
from collections.abc import Mapping

import music_affiliations as affiliations
import music_catalogue as music
from music_independence import release_keys
from written_ontology.public_names import key as name_key
from written_ontology.v1 import diagnosticity, pseudoalignment, scoring


VERSION = "music-motivation-1"


def _catalogue(records, resolved):
    """Use only the supplied recording metadata and a frozen index of reviewed credits."""
    if not isinstance(resolved, Mapping):
        raise ValueError("Expected frozen work credits")
    payload, members = music.catalogue(records)
    local, works, links = {}, defaultdict(set), []
    by_recording = defaultdict(list)
    for item, refs in zip(payload["items"], members, strict=True):
        if item[0] == "artist":
            continue
        rows = [records[i - 1] for i in refs]
        identity = affiliations.identity(item, payload["credits"], rows)
        for row in rows:
            local[row["id"]] = item[0] + ":" + identity.recording
        by_recording[identity.recording].extend(rows)
    for key, rows in by_recording.items():
        saved = resolved.get(key)
        if saved is None:
            continue
        answer = affiliations.reviewed(saved)
        for work in answer["works"]:
            # Medium belongs to the link, not the identity of an adaptation.
            target = "work:" + affiliations.digest(name_key(work["name"]))
            works[target].update(row["id"] for row in rows)
            links.append(dict(target=target, ids=[r["id"] for r in rows], **work))
    return local, works, links


def _assessment(key, kind, roles):
    return dict(proposition=dict(key=key, term=key, type=kind, ids=list(roles),
                                 relationship="interest"), pooled=dict(roles=roles))


def _shares(rows, readings):
    # Only verified claims compete. Do not nominate additional terms from metadata.
    result = pseudoalignment.align(rows, readings, include_fields=False)
    return {i: group["assigned"] for group in result["classes"] for i in group["ids"]}


def rank(records, terms, resolved, *, as_of, controls=False):
    """Score one authorized music snapshot before a question budget is applied.

    terms maps each reviewed artist/group/genre ID to (kind, citation IDs).
    resolved is the frozen recording -> affiliation decision index. The input
    boundary owns grants, name resolution and receipts. No answers enter here.
    """
    records = sorted(records, key=lambda r: r["id"])
    index = {r["id"]: r for r in records}
    if (len(index) != len(records) or any(r["source"] not in music.SOURCES or
            any(r.get(k, False) is not False for k in ("hidden", "revoked", "excluded"))
            for r in records) or len({(r.get("owner"), r.get("synthetic")) for r in records}) > 1):
        raise ValueError("Expected one eligible music inventory with distinct evidence IDs")
    local, works, work_links = _catalogue(records, resolved)
    releases = release_keys(records)
    # Evaluate counterevidence on the original event. Pool only positive votes.
    roles = diagnosticity.roles_for(records, "work", "interest",
        readings={i: "against" if r["action"] == "Rating" else "targeted"
                  for i, r in index.items()})
    eligible = {i for i in local if diagnosticity.FACTOR[roles[i]]}
    choices = {}
    for i in eligible:
        event = diagnosticity.decision_id(index[i])
        choices[i] = releases.get(event, event)
    rows = [dict(index[i], event=choices[i]) for i in sorted(eligible)]
    readings, links = [], {}
    for key, (kind, ids) in terms.items():
        if (kind not in {"person", "group", "genre"} or not ids or len(set(ids)) != len(ids)
                or not set(ids) <= index.keys() or key.startswith(("track:", "album:", "work:"))):
            raise ValueError("Invalid or unbound music proposal")
        links[key] = (kind, sorted(ids))
    links.update({key: ("work", sorted(ids)) for key, ids in works.items()})
    for key, (kind, ids) in sorted(links.items()):
        readings.append(_assessment(key, kind, {i: "indirect" for i in ids if i in eligible}))
    direct = defaultdict(dict)
    for i in sorted(eligible):
        direct[local[i]][i] = "targeted"
    alternatives = [_assessment(key, "work", actions) for key, actions in direct.items()]
    assignments = {"song_first": _shares(rows, readings + alternatives)}
    if controls:
        assignments["shared_only"] = _shares(rows, readings)
        assignments["full_credit"] = None

    # Apply action strength, dates and diminishing returns identically in every
    # arm. An indirect graph route must not restore the unallocated credit.
    weights = scoring.Weights(bool(records and records[0].get("synthetic", False)))
    scores = {}
    for key, (kind, ids) in sorted(links.items()):
        evidence = [index[i] for i in ids if i in eligible]
        target = "concept" if kind == "genre" else kind
        action_roles = diagnosticity.roles_for(evidence, target, "interest")
        row = dict(key=key, label=key, kind=target, claim=dict(relationship="interest"),
                   receipt=None, answer=None, basis="inferred", confidence="supported",
                   dimensions={}, diagnosticity=dict(roles=action_roles))
        votes = [dict(v, event=choices[v["id"]], path=[])
                 for v in scoring._votes(row, evidence, as_of, weights)]
        scores[key] = dict(ids=ids, kind=kind, choices=len({v["event"] for v in votes} - {None}))
        for arm, shares in assignments.items():
            weighted = [dict(v, strength=v["strength"] * (shares[v["id"]][key] if shares is not None else 1.))
                        for v in votes]
            scores[key][arm] = scoring._score(row, weighted, weights)["importance"]
    return dict(version=VERSION, scores=scores, local=local, choice_by_id=choices,
                shares=assignments["song_first"],
                work_links=work_links)


def compare(scores, answers, budgets, *, arm="song_first"):
    """Evaluate only rated IDs. False and non-card are distinct outcomes."""
    if (not answers or not answers.keys() <= scores.keys()
            or set(answers.values()) - {"yes", "no", "neutral"}):
        raise ValueError("Expected effective votes matching the frozen inventory")
    order = sorted(answers, key=lambda i: (-scores[i][arm], i))
    result = {}
    for n in budgets:
        if type(n) is not int or not 0 <= n <= len(order):
            raise ValueError("Question budget outside rated inventory")
        retained, deferred = order[:n], order[n:]
        result[n] = dict(kept=retained, true=sum(answers[i] == "yes" for i in retained),
                         false_avoided=sum(answers[i] == "no" for i in deferred),
                         non_cards_avoided=sum(answers[i] == "neutral" for i in deferred),
                         missed=[i for i in deferred if answers[i] == "yes"])
    return result
