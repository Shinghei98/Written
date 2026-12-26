"""Pool current, evidence-bound findings and select cards once, locally."""
from __future__ import annotations

from copy import deepcopy
import re


import concise_profile as cp
import concise_questions as cq
import music_catalogue
import ontology_deck
from datetime import datetime, timezone
import role_questions
import run_sol_analysis as sol
import sol_workload as workload
import topic_metadata as metadata
import topic_taxonomy as taxonomy
from written_ontology import sol_questions as sq
from written_ontology.question_concepts import concept_key, question_id
from written_ontology import public_names, observation_rows, term_policy
from written_ontology.v1 import catalogue, claim_merging, composition, diagnosticity, extraction, subjects
from written_ontology.v1.claims import alias_key
from written_ontology.sol_contract import validate_claims

# Version of the stored RPC envelope (0511). Selection versions live in the swipe trace.
# Receipt schema, independent of the active selection version carried in ontology.
VERSION = "written-card-policy-v2"
# Each form fixes both the relationship and the exact wording allowed on the wire.
FORMS = dict(city="visit", activity="participation", occasion="participation",
             screen="watch", game="play", book="read", topic="preference",
             specialty="preference", cuisine="preference", genre="preference",
             creator="preference")
CATEGORIES = {"specialty": "topic"}
# Preserve the term type in the graph. Reuse existing phone intents for
# typed preferences and public event actions from the direct reader.
_RELATIONS = {**FORMS, **{f: "preference" for f in ontology_deck._FORMS if f.startswith("interest_")},
              "attended": "participation", "participated": "participation"}
_PUBLIC = {form for form, (kind, *_) in ontology_deck._FORMS.items()
           if kind in {"person", "group", "organization", "work", "place", "event"}}
CATEGORIES.update({f: "topic" for f in _RELATIONS if f.startswith("interest_")})
CATEGORIES.update(interest_person="creator", interest_group="creator", attended="occasion", participated="occasion")
def _hint(claim):
    # The independent reader sees only structurally compatible annotations.
    # A damaged proposal cannot mint a term, fill in a missing fact or erase a claim.
    hint = claim.get("ontology")
    if not isinstance(hint, dict):
        return None
    status, normalized = extraction._annotation([dict(hint, id=1)], claim)
    return normalized if status == "proposed" else None


def _input(data, excluded):
    claims, evidence = data["claims"], data["evidence"]
    validate_claims([{k: c[k] for k in sol.CLAIM["properties"]} for c in claims], evidence)
    index = {e["id"]: e for e in evidence}
    if len(index) != len(evidence):
        raise ValueError("Duplicate evidence ID")
    excluded = set(excluded)
    if not excluded <= index.keys():
        raise ValueError("Unknown excluded evidence")
    rows, seen, records, events, meta = [], set(), {}, {}, {}
    for claim in claims:
        key = claim["id"]
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("Ambiguous claim ID")
        seen.add(key)
        ids = claim["ids"]
        # A mixed claim's label or explanation could itself reveal a withheld record.
        if excluded.intersection(ids):
            continue
        rank = len(rows) + 1
        for i in ids:
            if i in records:
                continue
            e = index[i]
            source, action, context = e["source"], e["action"], e["context"]
            if (not all(isinstance(s, str) for s in (source, action, context))
                    or not source or not action or source == "user"
                    or any(e.get(flag) for flag in ("synthetic", "excluded", "hidden", "revoked"))):
                raise ValueError("Invalid observation")
            if action == "Unverified AI interpretation":
                context = "[unverified interpretation only]"
            elif e.get("music") or (e.get("photo") and e.get("scan")):
                context = observation_rows.grounding_text(e)
            event = events.setdefault(e["event"], len(events)+1) if e.get("event") else None
            records[i] = [len(records)+1, event, source, action, e.get("date"), context]
        meta[rank] = [[n, event, source, action, metadata._day(day)]
                      for n,event,source,action,day,_ in (records[i] for i in ids)]
        rows.append(dict(id=key, rank=rank, kind=claim["kind"], label=claim["label"],
                         reason=claim["reason"], confidence=claim["confidence"], ids=ids, ontology=_hint(claim),
                         sources=sorted({index[i]["source"] for i in ids})))
    return rows, records, meta


def _modifiers(row):
    proof = row.get("composition")
    return proof["qualifiers"] if isinstance(proof, dict) else ()


def remap_observations(row, numbers):
    """Keep evidence references together when a panel is renumbered."""
    for group in (*row.get("readings", ()), *_modifiers(row)):
        group["ids"] = [numbers[i] for i in group["ids"]]


def claim_digest(claim):
    return cp.digest({k:claim[k] for k in sol.CLAIM["properties"]})


def _nonmusic_identity(decision, row, credited, directory):
    form = decision["form"]
    kind, _, domain, _ = ontology_deck._FORMS[form]
    subject = decision.get("subject", row["label"])
    label = public_names.display(subject)
    if form == "creator":
        kind = ontology_deck.creator_kind(label, (row["ontology"],))
    if not catalogue.card_identity_supported(kind, (domain or decision.get("domain"),)):
        return False
    pair = public_names.pair(subject)
    if any(public_names.key(name) in credited for name in (pair.variants() if pair else (label,))):
        return False
    classification = directory.music_identity(kind, subject) if directory else None
    if classification is None:
        # A sealed legacy decision attests only the role visible in the cited data.
        return decision.get("nonmusic_identity") is True
    return classification is False


def _direct_selection(data, rows, records, meta, owner, directory, excluded):
    """Resolve review-local numbers after filtering, in global finding order."""
    keys = {c["id"]: c.get("draft_key", c["id"]) for c in data["claims"]}
    canonical = {keys[c["id"]]: c for c in data["claims"]}
    if len(canonical) != len(data["claims"]):
        raise ValueError("Ambiguous claim identity")
    eligible = sol.recall.investigable({e["id"]: e for e in data["evidence"]})
    reviews = sol.recall._eligibility(data["eligibility"], canonical, eligible, data.get("investigation"))
    reviewed, decisions = [], []
    credited = music_catalogue.identity_keys(row for key, row in eligible.items() if key not in excluded)
    off_deck = {}
    for row in rows:
        entry = reviews[keys[row["id"]]]
        d, = deepcopy(entry["decisions"])
        # Keep the sealed finding and its witnesses intact. Exclude it before
        # pooling, so it cannot contribute a question, a vote or a parent.
        if term_policy.excluded_finding(row["ontology"], d, row["sources"]):
            off_deck[row["id"]] = "exclude"
            continue
        d.pop("list_class", None)  # Display metadata stays on the sealed Memory.
        d.pop("memory_term", None)
        form = d["form"]
        if d.get("memory_only") is True:
            if form != "record" or row["confidence"] != "supported":
                raise ValueError("Invalid memory-only finding")
            off_deck[row["id"]] = "internal"
            continue
        if form in {"creator", "interest_person", "interest_group", "group", "solo"}:
            if not _nonmusic_identity(d, row, credited, directory):
                off_deck[row["id"]] = "exclude"
                continue
            d["nonmusic_identity"] = True
        rank = row["rank"]
        numbers = {n:records[k][0] for n,k in enumerate(row["ids"], 1)}
        remap_observations(d, numbers)
        if d["form"] != "record":
            d["relation"] = _RELATIONS[d["form"]]
        d.update(refs=[rank], review_ranks=[rank], reason=row["reason"],
                 tier="independent", dimensions=dict.fromkeys(catalogue.DIMENSIONS, "unknown"),
                 motive="experience" if row["kind"] == "experience" else "taste",
                 request_sha256=entry["request_sha256"], response_sha256=entry["response_sha256"])
        decisions.append(d)
        reviewed.append((rank,))
    result = _select(data, rows, records, meta, reviewed, decisions, owner, directory)
    result["outcomes"].update(off_deck)
    return result


def _scope(row, hints):
    original = row["subject"]
    value = original if isinstance(original,dict) and "unit" in original else public_names.display(original)
    return subjects.resolve(row["form"], value, hints)


def _public_subjects(decisions, rows, records, directory=None):
    """Resolve names before pooling. A spelling alone supplies no evidence."""
    names = public_names.Index(directory)
    identities = []
    for d in decisions:
        form = d["form"]
        if "subject" not in d:
            continue
        original = d["subject"]
        if form == "genre":
            d["parents"] = list(dict.fromkeys(composition.music_name(p) for p in d["parents"]))
        if form in subjects.UNITS:
            hints = [sol._resolve(rows,n)["ontology"] for n in d["refs"]]
            text, reason = _scope(d, [h for h in hints if h])
            if form == "genre" and not reason:
                display = composition.music_name(text)
                if display != text:
                    # Only rephrase a reviewed genre. A person's works,
                    # ownership or a preference for a format stay distinct.
                    for n in d["refs"]:
                        row = sol._resolve(rows, n)
                        hint = row["ontology"]
                        if (hint and hint["type"] == "concept"
                                and sq._norm(hint["term"]) == sq._norm(text)):
                            row["ontology"] = dict(hint, term=display)
                    text = display
            d["subject"] = text
            if reason:
                d.update(tier="subordinate", scope_reason=reason)
            if not isinstance(original,dict) or "unit" in original or reason:
                continue
        d["subject"] = public_names.display(original) if isinstance(original,dict) else original
        kind = ontology_deck._FORMS[form][0]
        if form not in _PUBLIC and not isinstance(original,dict):
            continue
        if form == "creator":
            kind = ontology_deck.creator_kind(d["subject"], (sol._resolve(rows,n)["ontology"] for n in d["refs"]))
        # Resolve across panels, but only a grounded panel may introduce a
        # spelling. A context-only or unrelated citation cannot supply aliases.
        proposed = public_names.pair(original) if isinstance(original, dict) else None
        labels = proposed.variants() if proposed else (d["subject"],)
        texts = [records[i][-1] for i, role in _panel_roles(d,rows,records).items()
                 if diagnosticity.FACTOR[role]]
        if any(sq._mentions(sq._norm(s), t) for s in labels for t in texts):
            names.observe(kind,original,d["response_sha256"])
        identities.append((d,kind))
    for d,kind in identities:
        label = d["subject"]
        name, state = names.identity(kind,label)
        d["name_resolution"] = dict(state=state)
        if state in ("bilingual", "identical"):
            d["name_resolution"]["response_sha256"] = names.sources[kind, name or public_names.key(label)]
        if name:
            if state == "catalogue":
                d["name_resolution"]["concept"] = names.published[kind,name]
            d.update(subject=name.display,public_name=name.wire())
            for n in d["refs"]:
                row = sol._resolve(rows,n)
                hint = row["ontology"]
                if hint and hint["type"] == kind and names.resolve(kind,hint["term"]) == name:
                    row["ontology"] = dict(hint,term=name.display)
        elif state != "identical":
            d["unresolved_name"] = True


def _spellings(d):
    if name := d.get("public_name"):
        return public_names.pair(name).variants()
    return (d["subject"],)


def _eligible(d, rows, records):
    """Keep question grammar and citation integrity independent from strength."""
    form = d["form"]
    if d["diagnosticity"]["verdict"] != "ask" or d["relation"] != _RELATIONS[form]:
        return False
    subject = d["subject"]
    verb = {"attended":"attended ", "participated":"participated in "}.get(form, "")
    d["wording"] = cq.wording(dict(d, subject=verb + subject), titles=True)
    if d.get("unresolved_name") or not d["wording"] or subject != subject.strip():
        return False
    primary = [sol._resolve(rows,n) for n in d["refs"]]
    roles = d["diagnosticity"]["roles"]
    evidence = [records[i] for c in primary for i in c["ids"]
                if diagnosticity.FACTOR[roles.get(i, "context")]]
    if not evidence:
        return False
    named = form in _PUBLIC
    spellings = {sq._norm(s) for s in _spellings(d)}
    if any(c["ontology"] and c["ontology"]["type"] == "character"
           and sq._norm(c["ontology"]["term"]) in spellings for c in primary):
        return False
    if named:
        # Never draw a public identity from an unrelated card or a model response.
        texts = [e[-1] for e in evidence]
        if not any(sq._mentions(name, text) for name in spellings for text in texts):
            return False
    elif sq._UNSAFE.search(sq._norm(subject)):
        return False
    if form == "cuisine" and not re.search(r"\b(?:food|cuisine)$", subject, re.I):
        return False
    if form == "activity" and not re.search(r"\b[\w-]+ing\b", subject, re.I):
        return False
    return True


def _diagnose(d, rows, records, *, enjoyment=False, tag=None):
    """Use observation aliases only inside their own reviewed claim set."""
    kind, action = d["target_type"], d["action"]
    if enjoyment:
        action = ""
    column = "enjoyment" if enjoyment else "role"
    aliases = {n: g[column] for g in d["readings"] for n in g["ids"]}
    observations, readings = [], {}
    claims = [sol._resolve(rows, n) for n in d["refs"]]
    for claim in claims:
        for key in claim["ids"]:
            n, event, source, observed, date, text = records[key]
            if key in readings or observed == "Unverified AI interpretation":
                continue
            readings[key] = aliases.get(n, "context")
            observations.append(dict(id=key, source=source, event=event, action=observed, date=date, context=text))
    relation = "experience" if action else "interest"
    roles = diagnosticity.roles_for(observations, kind, relation, action, readings=readings)
    if not enjoyment and (not tag or kind == "concept"):
        _check_target(d, claims, observations, roles, records, annotation=tag)
    tier = d["tier"]
    if enjoyment and (proof := d["structure"].get("proof")):
        # A distinctive attempt is not a distinctive preference.
        if composition.assess(dict(d, composition=proof), [], observations, roles).hold:
            tier = "subordinate"
    scope = "standalone" if tier == "independent" else "detail"
    return diagnosticity.evaluate_roles(observations, relation, roles, scope=scope)


def _counts(refs, assessment, records, meta):
    positive = {records[k][0] for k, role in assessment["roles"].items()
                if diagnosticity.FACTOR[role]}
    def observation(row):
        i, event, source, action, day = row
        event = diagnosticity.decision_id(dict(action=action, event=event))
        return [i, event, source, action, day]
    return metadata.summary(refs, {n:[observation(r) for r in meta[n] if r[0] in positive] for n in refs})


def _pooled_signal(assessment):
    """Describe the assessed roles for older consumers. Never an input to scoring."""
    roles = assessment["roles"].values()
    if "diagnostic" in roles or "targeted" in roles:
        return "targeted"
    if assessment["verdict"] == "ask" and assessment["strength"] != "weak":
        return "convergent"
    return "contextual" if "indirect" in roles or "context" in roles else "none"


def _panel_roles(d, rows, records, column="role"):
    """Resolve local numbers only through the panel's permitted citations."""
    aliases = {n: g.get(column, "context") for g in d["readings"] for n in g["ids"]}
    return {i: aliases.get(records[i][0], "context")
            for n in d["refs"] for i in sol._resolve(rows, n)["ids"]
            if records[i][3] != "Unverified AI interpretation"}


def _combine(group, rows, records):
    """Union witnesses before deciding. No review gets a vote for being repeated."""
    if len(group) == 1:
        return group[0][0]
    # Retain the most specific reviewed form and any explicit prerequisite.
    # A private record alone can never supply a question.
    def representative(pair):
        d, readings = pair
        positive = any(diagnosticity.FACTOR[role] for role in readings.values())
        return (d["form"] != "record", positive,
                bool(d.get("parents")), d["form"] not in ("topic", "creator", "occasion"))
    first, _ = max(group, key=representative)
    panels = [d for d, _ in group]
    def union(key, items=panels):
        return list(dict.fromkeys(i for d in items for i in d.get(key, ())))
    def votes(mappings):
        agreed, conflicts = claim_merging.pooled_readings(mappings)
        # Never choose a stronger interpretation of a disputed observation.
        for i, alternatives in conflicts.items():
            agreed[i] = "against" if "against" in alternatives else "context"
        return agreed

    roles = votes(readings for _, readings in group)
    enjoyment = votes(_panel_roles(d, rows, records, "enjoyment")
                      for d in panels if d.get("follow_up"))
    first["readings"] = [dict(ids=[records[i][0]], role=role, enjoyment=enjoyment.get(i, "context"))
                         for i, role in roles.items()]
    first["pooled_ranks"] = union("review_ranks")
    refs = union("refs")
    first["refs"], first["claim_ids"] = refs, union("claim_ids")
    if first["form"] != "record":
        first["follow_up"] = bool(enjoyment)
        first["parents"] = list({sq._norm(p):p for p in union("parents")}.values())
    for part in _modifiers(first):
        part["ids"] = list(dict.fromkeys(i for d in panels for p in _modifiers(d)
                                        if p["text"] == part["text"] for i in p["ids"]))
    for d in panels:
        if d is not first:
            d.update(status="pooled", outcome="internal",
                     pooled_into=first["claim_ids"])
    return first


def _game_preferences(decisions, rows):
    """Fold preference witnesses into the game's liking question, never its play evidence."""
    play = {alias_key(d["subject"]) for d in decisions if d["form"] == "game"}
    interests = [d for d in decisions if d["form"] == "interest_work"]
    games = {alias_key(d["subject"]) for d in interests
             if any((sol._resolve(rows, n)["ontology"] or {}).get("domain") == "Games" for n in d["refs"])}
    for d in interests:
        key = alias_key(d["subject"])
        if key in play:
            d.update(form="game", relation=_RELATIONS["game"], follow_up=True)
            for reading in d["readings"]:
                reading.update(enjoyment=reading["role"], role="context")
        elif key in games:
            d["form"] = "record"


def _pool(decisions, rows, records):
    """Group only the same typed proposition within this owner's permitted snapshot."""
    _game_preferences(decisions, rows)
    groups = {}
    for index, d in enumerate(decisions):
        form = d["form"]
        d["claim_ids"] = [sol._resolve(rows, n)["id"] for n in d["refs"]]
        if form == "record":
            tag = sol._resolve(rows, d["refs"][0])["ontology"]
            kind, action, subject = tag["type"], tag["action"], tag["term"]
        else:
            d["category"] = CATEGORIES.get(form, form)
            kind, _, _, action = ontology_deck._FORMS[form]
            subject = d["subject"]
            if form == "creator":
                kind = ontology_deck.creator_kind(subject.strip(), (sol._resolve(rows,n)["ontology"] for n in d["refs"]))
        d["target_type"], d["action"] = kind, action
        key = (kind, action, alias_key(subject.strip()))
        if (d.get("scope_reason") or d.get("unresolved_name") or subject != subject.strip()):
            key += (index,)
        votes = _panel_roles(d, rows, records)
        groups.setdefault(key, []).append((d, votes))
    for group in groups.values():
        yield _combine(group, rows, records)


def _check_target(d, claims, evidence, roles, records, *, annotation=None):
    # Use only direct observations and their reviewed roles. Never consult the
    # user's previous responses, siblings' citations or raw withheld context.
    hints = [c["ontology"] for c in claims if c["ontology"]]
    target = d if annotation is None else dict(d, form="topic", subject=annotation["term"])
    if isinstance(d.get("composition"), dict):
        # Bind panel-local aliases to their stable evidence IDs. Unavailable
        # readings (including unverified interpretations) cannot distinguish.
        addresses = {records[e["id"]][0]: e["id"] for e in evidence}
        proof = dict(d["composition"], qualifiers=[
            dict(part, ids=[addresses.get(i) for i in part["ids"]]) for part in _modifiers(d)])
        target = dict(target, composition=proof)
    resolution = composition.assess(target, hints, evidence, roles)
    d["structure"] = dict(action=resolution.action, rule=resolution.rule)
    if d.get("nonmusic_identity") is True:
        d["structure"]["nonmusic_identity"] = True
    if "name_resolution" in d:
        d["structure"]["name"] = d["name_resolution"]
    if not resolution.hold and isinstance(target.get("composition"), dict):
        d["structure"]["proof"] = target["composition"]
    if resolution.hold:
        d.update(tier="subordinate", scope_reason=resolution.rule)


def _save_assessment(d, rows):
    """Keep the same direct evidence for a matching private graph entry."""
    result = d["diagnosticity"]
    d["signal"] = _pooled_signal(result)
    panel = list(dict.fromkeys(i for n in d.get("pooled_ranks", d["review_ranks"])
                               for i in sol._resolve(rows, n)["ids"]))
    d["_review_evidence_ids"] = panel
    for ref in d["refs"]:
        row = sol._resolve(rows, ref)
        hint = row["ontology"]
        if d["form"] != "record" and not (
                hint and hint["type"] == d["target_type"]
                and alias_key(hint["term"]) == alias_key(d["subject"].strip())
                and hint["action"] == d["action"]):
            continue
        row.update(_readings=result["roles"], _assessment=result, _scope=result["scope"],
                   _dimensions=d["dimensions"], _survives=d.get("survives"),
                   _pooled_claim_ids=d["claim_ids"],
                   _review_evidence_ids=panel)


def _assess(decisions, rows, records, meta):
    for d in decisions:
        result = d["diagnosticity"] = _diagnose(d, rows, records)
        d["status"] = "candidate" if _eligible(d, rows, records) else "hold"
        _save_assessment(d, rows)
        d["counts"] = _counts(d["refs"], result, records, meta)
        d["strength"], d["rule"] = result["strength"], result["rule"]
        if d["follow_up"]:
            d["enjoyment"] = _diagnose(d, rows, records, enjoyment=True)
            d["enjoyment_counts"] = _counts(d["refs"], d["enjoyment"], records, meta)
            d["follow_up"] = d["enjoyment"]["verdict"] == "ask"
    eligible, seen = [], set()
    for d in decisions:
        if d["status"] != "candidate":
            continue
        key = concept_key(d["wording"][0],d.get("public_name"))
        if key in seen:
            d["status"] = "hold"
            continue
        seen.add(key)
        eligible.append(d)
    # Bind the reader's proposed relationships only to supported subjects in
    # this response. A narrower finding keeps its own evidence and priority.
    roots = {(d["category"], sq._norm(d["subject"])): d["subject"]
             for d in eligible if not d["parents"]}
    pool = []
    for d in eligible:
        kind = d["category"]
        if d["target_type"] == "concept":
            detail = bool(d["parents"])
            scope = d["structure"]["scope"] = dict(version="scope-1", level="detail" if detail else "base")
            if detail:
                parents = [roots[kind, sq._norm(p)] for p in d["parents"] if (kind, sq._norm(p)) in roots]
                if not parents:
                    d.update(status="hold", scope_reason="unbound_parent")
                    continue
                d["parents"] = scope["parents"] = parents[:1] if d["form"] == "specialty" else parents
        d["status"] = "ask"
        pool.append(d)
    return pool


def _proposals(rows, pool):
    """Translate approved forms into stable wire questions. Only Deck selects."""
    questions = []
    fields = ("subject", "dimensions", "strength", "counts", "request_sha256",
              "response_sha256", "tier", "motive", "signal", "parents", "reason",
              "claim_ids", "category", "form")
    topics = {sq._norm(d["subject"]): d for d in pool if d["form"] == "topic"}
    for d in pool:
        text, intent = d["wording"]
        q = {k:d[k] for k in fields}
        q["structure"] = d["structure"]
        if "public_name" in d:
            q["public_name"] = d["public_name"]
        form = d["form"]
        primary = [sol._resolve(rows, n) for n in d["refs"]]
        hints = [r["ontology"] for r in primary if r["ontology"]
                 and sq._norm(r["ontology"]["term"]) == sq._norm(d["subject"])]
        domains = {h["domain"] for h in hints if h["domain"] in catalogue.DOMAINS}
        # The same clue may be reinterpreted in a different role. Do not copy
        # confidence or personal testimony from the old relationship to the new one.
        rel = "interest" if d["relation"] == "preference" else "experience"
        action = d["action"]
        matches = [h for h in hints if h["relationship"] == rel and h["action"] == action]
        basis = {h["basis"] for h in matches}
        supported = d["strength"] == "strong"
        q.update(id=question_id(text), question=text, intent=intent,
                 _readings=d["diagnosticity"]["roles"], _assessment=d["diagnosticity"],
                 _survives=d.get("survives"),
                 domain=next(iter(domains)) if len(domains)==1 else "",
                 basis="observed" if basis == {"observed"} and rel == "experience" else "inferred",
                 confidence="supported" if supported else "tentative",
                 _review_evidence_ids=d["_review_evidence_ids"], _target_type=d["target_type"])
        q["evidence_ids"] = list(dict.fromkeys(i for c in primary for i in c["ids"]))
        if form == "specialty":
            parent = topics[sq._norm(d["parents"][0])]
            q["parents"] = [parent["subject"]]
            q["requires_yes"] = question_id(parent["wording"][0])
        questions.append(q)
        if d["follow_up"]:
            verb = "like" if form == "game" else "enjoy"
            follow = f"Do you {verb} {d['subject']}?"
            roles = d["enjoyment"]["roles"]
            # Do not attach a participation judgment as a taste feature in a swipe receipt.
            child = dict(q, id=question_id(follow), question=follow, _readings=roles, _assessment=d["enjoyment"], _survives=None,
                         counts=d["enjoyment_counts"], dimensions=dict.fromkeys(taxonomy.DIMENSIONS, "unknown"),
                         motive="taste", basis="inferred", intent=form + "_preference",
                         strength=d["enjoyment"]["strength"], confidence="tentative",
                         requires_yes=q["id"],
                         reason="Separate signs of personal choice leave enjoyment open.")
            child["signal"] = _pooled_signal(d["enjoyment"])
            questions.append(child)
    return questions


def _outcomes(rows, decisions):
    """Private routing by original claim. One citation can support distinct propositions.

    A useful question about a different relationship cannot upgrade the original.
    Freeze claim eligibility before ordering cards. Details remain private context.
    """
    routes = {r["id"]: "internal" for r in rows}
    priorities = ("exclude", "internal", "ask")
    seen = set()
    def retain(key, route):
        if key not in seen or priorities.index(route) > priorities.index(routes[key]):
            routes[key] = route
        seen.add(key)

    reviewed = {n for d in decisions if d["form"] != "record" for n in d["refs"]}
    for d in decisions:
        if d["form"] == "record":
            for n in d["refs"]:
                if n not in reviewed:
                    retain(sol._resolve(rows, n)["id"], d["outcome"])
            continue
        kind, action = d["target_type"], d["action"]
        rel = "experience" if action else "interest"
        outcome = "ask" if d["status"] == "ask" else (
            "exclude" if d["diagnosticity"]["outcome"] == "exclude" else "internal")
        d["outcome"] = outcome
        if "enjoyment" in d:
            d["preference_outcome"] = "ask" if d["follow_up"] and outcome == "ask" else "internal"
        for n in d["refs"]:
            c = sol._resolve(rows, n)
            tag = c["ontology"]
            if tag and (tag["type"] != kind or sq._norm(tag["term"]) != sq._norm(d["subject"])):
                continue
            if c["kind"] == rel and (not tag or tag["action"] == action):
                retain(c["id"], outcome)
            elif c["kind"] == "interest" and action and "preference_outcome" in d:
                retain(c["id"], d["preference_outcome"])
    return routes


def _as_of(data):
    if data.get("snapshot"):
        return datetime.fromisoformat(data["snapshot"]).date()
    return datetime.now(timezone.utc).date()


def _places(decisions, rows):
    """Private links into the sealed inventory. Observation dates are not stay dates."""
    places = []
    for d in decisions:
        if d["form"] != "city" or d.get("status") != "ask":
            continue
        subject = d["subject"].strip()
        refs = [sol._resolve(rows, n) for n in d["refs"]]
        ids = list(dict.fromkeys(i for c in refs for i in c["ids"]))
        if sq._UNSAFE.search(subject):
            continue
        fields = dict(relation="visited", basis="candidate")
        places.append(dict(subject=subject, claim_ids=[c["id"] for c in refs],
                           evidence_ids=ids, **fields))
    return places


def select(data, cache=None, guard=None, *, excluded=(), owner=None, directory=None):
    """Only complete direct findings may reach local pooling."""
    if "eligibility" not in data:
        raise ValueError("Missing direct findings")
    if owner is not None and any("owner" in e and str(e["owner"]) != str(owner)
                                 for e in data["evidence"]):
        raise ValueError("Mixed evidence owners")
    rows, records, meta = _input(data, excluded)
    return _direct_selection(data, rows, records, meta, owner, directory, set(excluded))


def _select(data, rows, records, meta, reviewed_ranks, decisions, owner, directory=None):
    _public_subjects(decisions, rows, records, directory)
    # Exclude mixed/withheld claims from the graph as well as the reader. Never
    # bring raw AI interpretations back into a redacted contextual review.
    for ids in reviewed_ranks:
        witnesses = list(dict.fromkeys(i for n in ids for i in rows[n-1]["ids"]))
        for n in ids:
            rows[n-1]["_review_evidence_ids"] = witnesses
            # An annotation without an approved proposal is context only.
            # Approved proposals carry their own votes and never use this fallback.
            rows[n-1].setdefault("_scope", "detail")
    # Exact private annotations can supply evidence, never a new question.
    swipe = [d for d in decisions if d["form"] != "record"]
    used = {n for d in swipe for n in d["refs"]}
    for d in decisions:
        if d["form"] == "record":
            n, = d["refs"]
            tag = sol._resolve(rows, n)["ontology"]
            d["outcome"] = "internal"
            if n not in used and tag and tag["action"] != "lived_in":
                swipe.append(d)
                used.add(n)
    workload.checkpoint("pool_start")
    active = list(_pool(swipe, rows, records))
    workload.checkpoint("pool_done")
    pool = _assess([d for d in active if d["form"] != "record"], rows, records, meta)
    proposals = _proposals(rows, pool)
    for d in active:
        if d["form"] == "record":
            tag = sol._resolve(rows, d["refs"][0])["ontology"]
            result = d["diagnosticity"] = _diagnose(d, rows, records, tag=tag)
            _save_assessment(d, rows)
            d["outcome"] = "exclude" if result["outcome"] == "exclude" else "internal"
    # Keep the original rank lookup for decisions. Unfinished packets must
    # contribute neither ontology hints nor observations to graph scoring.
    reviewed = [r for r in rows if "_review_evidence_ids" in r]
    included = {i for r in reviewed for i in r["ids"]}
    allowed = dict(claims=reviewed, evidence=[
        dict(id=e["id"], event=e.get("event"), source=e["source"], action=e["action"],
             date=e.get("date"), context=records[e["id"]][-1])
        for e in data["evidence"] if e["id"] in included])
    workload.checkpoint("ontology_start")
    questions, audit = ontology_deck.select(proposals, allowed, owner=owner,
                                           as_of=_as_of(data))
    workload.checkpoint("ontology_done")
    # The graph can retain a supported proposition for review only. Reflect
    # that decision in the claim inventory as well as the playable deck.
    internal = {r["question_id"] for r in audit["rows"] if r["decision"] == "review_only"}
    for d in pool:
        if question_id(d["wording"][0]) in internal:
            d["status"] = "internal"
    outcomes = _outcomes(rows, active)
    role_questions.review_state(questions, {})
    return dict(version=VERSION, questions=questions, decisions=decisions, ontology=audit,
                outcomes={r["id"]:outcomes[r["id"]] for r in reviewed},
                places=_places(decisions, rows))
