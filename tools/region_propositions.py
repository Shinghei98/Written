"""Bind frozen contextual readings to their exact targets for the local region replay.

The input is an already verified, owner-scoped inventory. Old decisions and
questions are comparators. Neither determines the new support score.
"""
from collections import defaultdict

from motivation_trial import subject_granularity
from written_ontology.v1 import composition, diagnosticity
from written_ontology.v1.claim_merging import ClaimIdentityIndex, pooled_readings, review_bridge
from written_ontology.v1.claims import alias_key, digest


def _identity(target):
    identity = (target["type"], alias_key(target["term"]), target["relationship"], target["action"])
    status, qualifier = target.get("status", "unknown"), target.get("qualifier", "")
    return identity if (status, qualifier) == ("unknown", "") else (*identity, status, qualifier)


def _aggregate_dimension(entries, name):
    values = {e["dimensions"].get(name, "unknown") for e in entries}
    if not values or "unknown" in values:
        return "unknown"
    levels = ("high","medium","low") if name == "rival" else ("low","medium","high")
    return next(level for level in levels if level in values)


def _scope_review(entry, records):
    """Recheck the original subject on its own records before pooling aliases."""
    target = entry["target"]
    if target["type"] not in {"concept", "activity"}:
        return None
    review = entry["review"] or {}
    form = review.get("form")
    if form in (None, "record"):
        form = "topic" if target["type"] == "concept" else "activity"
    cited = [{"event":None, "context":"", "source":"", **records[i]} for i in entry["ids"]]
    roles = entry["roles"]
    if isinstance(review.get("composition"), dict):
        roles = diagnosticity.roles_for(cited, target["type"], target["relationship"],
            target["action"], readings={r["id"]:roles.get(r["id"],"context") for r in cited})
    # A typed, retained annotation preserves the identity of a pursuit.
    # A generic concept annotation alone contains no such declaration.
    registered = entry["merge_rule"] == "verified_term_id"
    unit = (review.get("subject") or {})
    typed = isinstance(unit, dict) and unit.get("unit") in {
        "language","instrument","collecting","cooking","baking","genre","cuisine"}
    pursuit = form == "activity" and target["type"] == "activity" and not entry["parent"]
    result = composition.assess(dict(review, form=form, subject=target["term"]),
                                [dict(target,parent=entry["parent"])], cited, roles,
                                verified_unit=registered or typed or pursuit)
    return result.rule if result.hold else None


def mapped_proposals(alignment):
    """Only typed, distinguishable metadata matches can nominate a new Ask.

    Credits without a resolved person/group identity remain in the map.
    An indirect role here is a connector prior, never a new Sol reading.
    """
    for key, target in alignment["targets"].items():
        if not target.get("lead_ids") or target["kind"] == "credit":
            continue
        ids = sorted(target["fields"])
        yield dict(key=key, term=target["term"], type="concept", relationship="interest",
                   action="", granularity="broad", parent="", claim_ids=[], ids=ids,
                   roles={eid: "indirect" for eid in ids}, basis="inferred",
                   rival="unknown", independence="unknown", prior=[], method="pseudoalignment",
                   can_infer=False, can_ask=True, eligibility_reason="provisional shared subject",
                   reason=f'The same {target["kind"]} appears across {target["choices"]} choices '
                          'with different alternatives. Evidence outside one choice gave it the '
                          'largest share on that choice. The indirect grade comes from metadata.')


def proposals(data, *, store=None, owner=None, verified_episode_ids=()):
    claims = {c["id"]: c for c in data["claims"]}
    if len(claims) != len(data["claims"]):
        raise ValueError("Duplicate original claim")
    records = {o["id"]:o for o in data["observations"]}
    all_ids = set(records)
    if len(all_ids) != len(data["observations"]):
        raise ValueError("Duplicate observation")
    entries, bridges = [], []
    retained = {(p["final_id"], p["key"]) for p in data.get("proposals",()) if
                p["disposition"] in {"keep","replace"} and p["final_id"] is not None}

    def add(target, c, *, method, review=None, roles=None, basis="inferred", parent="", exact=False):
        ids = c["ids"]
        if review:
            if c["id"] not in review["claim_ids"]:
                raise ValueError("Review belongs to a different claim")
            ids = list(dict.fromkeys(i for cid in review["claim_ids"] for i in claims[cid]["ids"]))
        if len(ids) != len(set(ids)) or not set(ids) <= all_ids or not set(roles or ()) <= set(ids):
            raise ValueError("Unbound frozen citation")
        if exact and not parent:
            parent = (c.get("annotation") or {}).get("parent", "")
        entry = dict(target=target, c=c, method=method, review=review,
                     roles=roles or {}, ids=ids, basis=basis, parent=parent, exact=exact)
        entries.append(entry)

    for c in claims.values():
        a = c.get("annotation") or {}
        valid = c["annotation_status"] == "proposed"
        target = ({k:a[k] for k in ("type","term","relationship","action","status","qualifier",
                                     "term_id","public_name") if k in a} if valid else
                  dict(type="record",term=c["label"],relationship="record",action=""))
        add(target, c, method="frozen claim", basis=a.get("basis") or c["basis"],
            parent=a.get("parent","") if valid else "", exact=True)
        for r in c["eligibility"]:
            t = r["target"]
            name = r.get("subject")
            if (t["type"] in {"group", "person", "organization", "work", "place", "event", "character"}
                    and isinstance(name, dict) and name.keys() == {"english", "original"}):
                t = dict(t, public_name=name)
            if valid and (bridge := review_bridge(target, r)):
                bridges.append(bridge)
            same = _identity(target) == _identity(t)
            if r["target_match"] in {"exact","record"} and not same:
                raise ValueError("Mismatched reviewed proposition")
            # Even correct evidence for one activity cannot establish that it was enjoyed.
            add(t, c, method="saved exact review" if same else "separate reviewed relationship",
                basis=(a.get("basis") or c["basis"]) if same else "inferred",
                review=r, roles=r["roles"], exact=same)
            if (r["form"] in ("activity","game") and t["relationship"]=="experience"
                    and r["enjoyment_roles"]):
                taste = {**t, "relationship":"interest", "action":""}
                add(taste, c, method="separate enjoyment reading", review=r, roles=r["enjoyment_roles"])

    index = ClaimIdentityIndex([i["target"] for i in entries], bridges=bridges, store=store, owner=owner)
    groups = defaultdict(list)
    for entry in entries:
        group, canonical, rule = index.resolve(entry["target"], occurrence=entry["c"]["id"])
        entry.update(canonical=canonical, merge_rule=rule)
        entry["scope_hold"] = _scope_review(entry, records)
        groups[group].append(entry)

    verified_episode_ids = set(verified_episode_ids)
    result = []
    for identity, items in groups.items():
        t = items[0]["canonical"]
        members = sorted({"R" + digest(_identity(i["target"]))[:16] for i in items})
        merge_rules = sorted({i["merge_rule"] for i in items if i["merge_rule"] != "exact_typed_wording"})
        original = list(dict.fromkeys(i["c"]["id"] for i in items))
        exact_ids = {i["c"]["id"] for i in items if i["exact"]}
        ids = list(dict.fromkeys(k for i in items for k in i["ids"]))
        reviewed = [i for i in items if i["review"]]
        # A given role for an observation counts once across all paths. Leave
        # disagreement unknown, for a later reading, instead of cherry-picking.
        eligible = [i for i in reviewed if not i["scope_hold"]]
        roles, conflicts = pooled_readings(i["roles"] for i in eligible)
        matches = [i["review"] for i in eligible]
        # Primary specificity/independence/rival ratings concern the primary
        # relationship only. Its separate enjoyment reading lacks these ratings.
        dims = [i["review"] for i in eligible if i["method"] != "separate enjoyment reading"]
        tiers = {r.get("tier","unknown") for r in matches}
        tier = next((s for s in ("independent","subordinate","descriptor") if s in tiers),"unknown")
        standalone = [r for r in matches if not r.get("scope_reason") and
                      r.get("relation") != "unsupported" and r.get("tier")=="independent" and
                      r.get("motive") not in {"necessity","duty","incidental"}]
        public = t["type"] not in {"record","character"} and t["relationship"] in {
            "experience","interest","dislike","pet_ownership"}
        can_infer = bool(public and standalone)
        # This is an experimental decision region, not a signed playable card.
        # A previously unwritten question and a low historical queue priority
        # must not block asking about a defensible typed proposition here.
        # A verified proposition can nominate a cold-start question even when
        # optional eligibility annotation was absent. The recorded confidence
        # remains unknown. Never add a diagnostic reading or promote it to Infer.
        frozen_nomination = bool(public and not reviewed and all(i["exact"] and not i["scope_hold"] and
            not i["c"]["eligibility"] and i["c"]["annotation_status"] == "proposed" and
            (i["c"]["id"],i["c"].get("draft_key")) in retained for i in items) and any(
                records[k].get("action") and records[k]["action"].casefold().replace("_", " ") not in
                {"unverified ai interpretation","cancelled entry","canceled entry","declined invitation"}
                for k in ids))
        can_ask = can_infer or frozen_nomination
        held = next((i["scope_hold"] for i in items if i["scope_hold"]), None)
        eligibility_reason = ("internal relationship or literal record" if not public else
                              held if held and not can_ask else
                              "verified frozen nomination; citation-specific confidence unknown" if frozen_nomination else
                              "no matching saved review" if not reviewed else
                              "no independent eligible target" if not can_infer else
                              "standalone reviewed proposition")
        basis = {i["basis"] for i in items}
        parent = next((i["parent"] for i in items if i["parent"]), "")
        # An activity resolved from an instrument/language object and a typed
        # topic resolved as a field have scope metadata even without an explicit parent.
        granularity = subject_granularity(dict(t, parent=parent))
        units = {(r["subject"] or {}).get("unit") for r in matches if isinstance(r.get("subject"),dict)}
        if granularity == "unknown" and (t["type"]=="record" or units & {"language","instrument"}):
            granularity = "specific"
        if granularity == "unknown" and units & {"field","discipline","genre","cuisine"}:
            granularity = "broad"
        reasons = list(dict.fromkeys(r["reason"] for r in matches))
        if not reasons:
            reasons = list(dict.fromkeys(i["c"]["reason"] for i in items))
        enjoyment_only = reviewed and all(i["method"]=="separate enjoyment reading" for i in reviewed)
        if enjoyment_only:
            reasons = ["The saved review rated these citations separately for enjoyment."]
        original_labels = [i["c"]["label"] for i in items if i["exact"]]
        description = original_labels[0] if original_labels else (
            t["relationship"].capitalize()+" · "+t["term"]+(" · "+t["action"] if t["action"] else ""))
        independence = _aggregate_dimension(dims, "independence")
        positive_ids = {k for k, role in roles.items() if role in {"diagnostic", "targeted", "indirect"}}
        if len(positive_ids) > 1:
            # Singleton assessments cannot judge the independence of a new union.
            # Prefer a joint review covering the union, otherwise require source-
            # verified episode IDs before crediting independent corroboration.
            joint = [r for r in dims if positive_ids <= r["roles"].keys()]
            episodes = {records[k].get("event") for k in positive_ids}
            independence = (_aggregate_dimension(joint, "independence") if joint else
                            "high" if len(episodes) > 1 and episodes <= verified_episode_ids and None not in episodes
                            else "unknown")
        # Preserve existing IDs for unambiguous wording, including the canonical
        # survivor of a reviewed merge. Disambiguated registry identities have
        # their own keys even when two entities share a display label.
        key_basis = identity if identity[-2] in {"unresolved", "term_id"} else _identity(t)
        key = "R" + digest(key_basis)[:16]
        result.append(dict(key=key, **t, parent=parent, granularity=granularity,
            merge_members=members, merge_reasons=merge_rules, role_conflicts=conflicts,
            description=description,claim_ids=original,ids=ids,roles=roles, basis=basis.pop() if len(basis)==1 else "mixed",
            rival=_aggregate_dimension(dims,"rival"),independence=independence,
            dimensions_specificity=_aggregate_dimension(dims,"specificity"),tier=tier,
            can_infer=can_infer,can_ask=can_ask,frozen_nomination=frozen_nomination,
            eligibility_reason=eligibility_reason,
            historical_value=list(dict.fromkeys(r["value"] for r in matches)),
            reason=" ".join(reasons),
            aggregate=t["type"] == "record" and len(ids) > 1,
            prior=[dict(claim_id=c, outcome=claims[c]["previous_outcome"]) for c in original if c in exact_ids],
            method=", ".join(dict.fromkeys(i["method"] for i in reviewed)) or "frozen claim without matching readings"))
    return result
