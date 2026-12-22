"""Project one independently reviewed, currently permitted inventory into Ontology v1.

The in-memory catalogue, graph and predictions belong to this run alone. The
caller owns permissions, contextual review, wording and the final wire format.
This adapter never consults an earlier deck, feedback or a persistent vocabulary.
"""
from written_ontology.question_concepts import card_key
from written_ontology import public_names
from written_ontology.sol_pipeline import MODEL
from written_ontology.v1 import (
    VERSION, Packet, Proposition, Store, cards, catalogue, diagnosticity, extraction, links, scoring,
)
from written_ontology.v1.claims import alias_key, digest


# A one-off action ("sung in a choir") need not name a recurring public Event.
# Screen and book adaptations can share a Work while retaining separate actions.
# Form -> term type, known subtype, known domain, experience action (else interest).
_FORMS = {
    "city": ("place", "City", "Travel & geography", "visited"),
    "activity": ("activity", "", "", "tried"),
    "occasion": ("activity", "", "", "tried"),
    "screen": ("work", "", "Film & television", "watched"),
    "game": ("work", "Interactive work", "Games", "played"),
    "book": ("work", "", "Literature", "read"),
    "topic": ("concept", "", "", ""),
    "specialty": ("concept", "", "", ""),
    "cuisine": ("concept", "Cuisine", "Food & drink", ""),
    "genre": ("concept", "Genre", "Music", ""),
    "group": ("group", "Musical group", "Music", ""),
    "solo": ("person", "", "Music", ""),
    "creator": ("person", "", "", ""),
    "attended": ("event", "", "", "attended"),
    "participated": ("event", "", "", "participated"),
    **{"interest_" + kind: (kind, "", "", "") for kind in catalogue.TYPES
       if kind not in {"character", "concept", "place"}},
}
_UNVERIFIED = "Unverified AI interpretation"


def _index(items):
    result = {row["id"]: row for row in items}
    if len(result) != len(items):
        raise ValueError("Ambiguous review inventory")
    return result


def _packet(owner, synthetic, evidence, ids, sources):
    if len(set(ids)) != len(ids) or not set(ids) <= evidence.keys():
        raise ValueError("Review packet has missing or duplicate observations")
    rows = []
    for i in ids:
        e = evidence[i]
        if e["source"] == "user":
            raise ValueError("Feedback is not private inference evidence")
        # Mirror the independent reader's permitted context. The prepared IDs
        # retain the bindings behind the reader's local evidence/event numbers.
        context = ("[unverified interpretation only]" if e["action"] == _UNVERIFIED
                   else e["context"][:400].strip())
        rows.append(dict(id=i, owner=e.get("owner", owner), synthetic=e.get("synthetic", synthetic),
                         source=e["source"], action=e["action"], context=context,
                         date=e.get("date") or None, event=e.get("event") or None,
                         **{k: e[k] for k in ("hidden", "revoked", "excluded") if k in e}))
    return Packet(owner, MODEL, rows, allowed_sources=sources, synthetic=synthetic)


def _parents(q, previous):
    """Resolve factual classifications independently of answer prerequisites."""
    parents = [q["requires_yes"]] if "requires_yes" in q else []
    form = q["form"]
    refs = parents + q.get("skip_if_yes", [])
    if ("requires_any_yes" in q or not set(refs) <= previous.keys() or len(set(refs)) != len(refs)):
        raise ValueError("Unbound or ambiguous question prerequisites")
    if form in ("group", "solo"):
        if parents:
            raise ValueError("A genre cannot gate an artist")
        styles = {alias_key(r["subject"]): k for k,r in previous.items() if r["form"] == "genre"}
        names = [alias_key(n) for n in q["parents"]]
        if not set(names) <= styles.keys():
            raise ValueError("Unverified classification")
        return [styles[n] for n in names], "classified_as"
    if form == "specialty":
        if (not parents or previous[parents[0]]["form"] != "topic"
                or [alias_key(previous[parents[0]]["subject"])] != [alias_key(p) for p in q["parents"]]):
            raise ValueError("Unverified factual parent")
        return parents, "is_a_type_of"
    if q["intent"] in ("activity_preference", "game_preference"):
        parent = previous.get(q.get("requires_yes"))
        if (form not in ("activity", "game") or q["intent"] != form + "_preference"
                or not parent or parent["form"] != form or parent["intent"] != form + "_experience"
                or alias_key(parent["subject"]) != alias_key(q["subject"])):
            raise ValueError("Unbound participation question")
    elif parents:
        raise ValueError("Unexpected question prerequisite")
    return parents, None


def _term(kind, name):
    if pair := public_names.pair(name):
        name = pair.english
    return digest(["reviewed-term-1", kind, alias_key(name)])


def _hint(claim):
    hint = claim.get("ontology")
    if isinstance(hint, dict) and claim["kind"] in ("interest", "experience"):
        status, normalized = extraction._annotation([dict(hint, id=1)], claim)
        if status == "proposed":
            return normalized


def creator_kind(subject, hints):
    exact = {h["type"] for h in hints if h and alias_key(h["term"]) == alias_key(subject)}
    return "group" if exact == {"group"} else "person"


def _catalogue(store, owner, questions, hints):
    terms, keys, origins = {}, {}, {}
    concepts, duplicates = set(), []
    # Register one term per typed canonical subject before scoring. In particular
    # two media for one Work must not race to supply incompatible metadata.
    for q in questions:
        kind, subtype, domain, action = _FORMS[q["form"]]
        if q["form"] == "creator":
            kind = q.get("_target_type") or creator_kind(q["subject"], (hints.get(ref) for ref in q["claim_ids"]))
        if q["intent"] in ("activity_preference", "game_preference"):
            action = ""
        term = _term(kind, q.get("public_name",{}).get("english",q["subject"]))
        prop = Proposition(term, "experience" if action else "interest", action)
        key, concept = prop.key(owner), card_key(q)
        if key in origins or concept in concepts:
            duplicates.append(dict(question_id=q["id"], proposition=key,
                                   decision="duplicate", selected=False))
            continue
        if q["id"] in keys:
            raise ValueError("Conflicting question identity")
        concepts.add(concept)
        keys[q["id"]] = key
        origins[key] = (q, prop, q["claim_ids"])
        meta = terms.setdefault(term, dict(kind=kind, label=q["subject"], domains=set(), subtypes=set()))
        domain = domain or q.get("domain")
        if domain:
            meta["domains"].add(domain)
        elif kind in {"person", "group"}:
            # One pooled identity can have several independently supported public roles.
            meta["domains"].update(h["domain"] for ref in q["claim_ids"]
                                   if (h := hints.get(ref)) and h["type"] == kind
                                   and h["domain"] in catalogue.DOMAINS)
        if subtype:
            meta["subtypes"].add(subtype)

    for term, meta in terms.items():
        store.register(term, meta["kind"], meta["label"], domains=sorted(meta["domains"]),
                       subtypes=sorted(meta["subtypes"]), seed=True)
    return origins, keys, set(terms), duplicates


def _record(store, owner, questions, claims, evidence, audit):
    hints = {ref: tag for ref, c in claims.items() if (tag := _hint(c))}
    sources = frozenset(e["source"] for e in evidence.values())
    origins, keys, terms, audit["duplicates"] = _catalogue(store, owner, questions, hints)
    used = {ref for _, _, refs in origins.values() for ref in refs}
    packets, previous, after, assessments = {}, {}, {}, {}

    def record(item, prop, refs, basis, **kwargs):
        if not refs or not set(refs) <= claims.keys():
            raise ValueError("Question outside reviewed claims")
        cited = list(dict.fromkeys(i for ref in refs for i in claims[ref]["ids"]))
        panel = tuple(item.get("_review_evidence_ids", item.get("evidence_ids", cited)))
        if panel not in packets:
            packets[panel] = _packet(owner, store.synthetic, evidence, panel, sources)
        packet = packets[panel]
        # Unverified AI context was redacted during review.
        direct = [e.id for e in packet.cited(cited) if e.action != _UNVERIFIED]
        receipt = store.record(packet, prop, direct, basis=basis, confidence=item["confidence"],
                     readings=item.get("_readings"), scope=item.get("_scope", "standalone"),
                     survives=item.get("_survives"),
                     policy=cards.POLICY, reason=item["reason"].strip(), **kwargs)
        if "_assessment" in item:
            assessments[receipt] = item["_assessment"]

    # The reviewer can propose a child before its parent. Each supported
    # classification or prerequisite refers to a root.
    ordered = sorted(origins, key=lambda k: bool(
        origins[k][0].get("requires_yes") or origins[k][0]["form"] in ("group", "solo")))
    for key in ordered:
        q, prop, refs = origins[key]
        parents, relation = _parents(q, previous)
        previous[q["id"]] = q
        after[key] = [keys[p] for p in q.get("skip_if_yes", [])]
        if ("inherit_ids" in q or "auto_verify_ids" in q or len(set(refs)) != len(refs)
                or not set(refs) <= claims.keys()
                or {i for ref in refs for i in claims[ref]["ids"]} != set(q["evidence_ids"])
                or not set(q["evidence_ids"]) <= set(q.get("_review_evidence_ids", q["evidence_ids"]))
                or len(q["evidence_ids"]) != len(set(q["evidence_ids"]))):
            raise ValueError("Unbound question citations")
        if relation:
            with store.db:
                for p in parents:
                    parent = origins[keys[p]][1]
                    links.link(store.db, prop.term, relation, parent.term, verified=True)
                    audit["links"].append(dict(source=key, relation=relation, target=keys[p]))
        record(q, prop, refs, q["basis"], dimensions=q["dimensions"],
               question=q["question"], value=q["reason"].strip(), requires=[] if relation == "classified_as" else [keys[p] for p in parents])

    # Optional Stage 2 annotations on the remaining reviewed claims can identify
    # a scoring scope. They can neither define a link nor supersede a question.
    for ref, tag in hints.items():
        # Residence has its own statement-level check. A subject annotation
        # cannot establish who made the statement, where or during what period.
        if ref in used or tag["action"] == "lived_in":
            continue
        c = claims[ref]
        term = _term(tag["type"], tag["term"])
        prop = Proposition(term, tag["relationship"], tag["action"])
        key = prop.key(owner)
        if key in origins or not any(evidence[i]["action"] != _UNVERIFIED for i in c["ids"]):
            continue
        if term not in terms:
            domains = [tag["domain"]] if tag["domain"] in catalogue.DOMAINS else []
            store.register(term, tag["type"], tag["term"], domains=domains)
            terms.add(term)
        refs = c.get("_pooled_claim_ids", [ref])
        record(c, prop, refs, tag["basis"], dimensions=c.get("_dimensions"))
        origins[key] = (None, prop, refs)
    return origins, {p.fingerprint for p in packets.values()}, after, assessments


def select(questions, data, *, owner, as_of, study=False):
    """Return ordered transport questions and a private, label-free scoring audit."""
    claims, evidence = _index(data["claims"]), _index(data["evidence"])
    owner = str(owner) if owner is not None else digest(["private-review", sorted(evidence)])
    with Store(synthetic=data.get("synthetic", False)) as store:
        weights = scoring.Weights(store.synthetic)
        versions = dict(ontology_version=VERSION, scoring_version=scoring.POLICY,
                        selection_version=cards.POLICY, as_of=as_of.isoformat(),
                        weights_sha256=weights.version)
        audit = dict(**versions, links=[], rows=[])
        origins, grants, after, assessments = _record(store, owner, questions, claims, evidence, audit)
        comparisons = {k for k, (q, _, _) in origins.items()
                       if study and q and q["form"] == "specialty"}
        deck = cards.Deck(store, owner, as_of=as_of, eligible_packets=grants, weights=weights,
                          sample=False, assessments=assessments)
        # Registration needs parents first. Preserve the investigator's original
        # order for delivery, subject only to actual answer prerequisites.
        rows, scores, selected = deck.schedule(comparisons=comparisons, after=after,
                                                proposal_order=origins)
        output = {}
        for key, score in scores.items():
            row, (q, prop, refs) = rows[key], origins[key]
            positive = {i for ids in score["sources"].values() for i in ids}
            events = {diagnosticity.decision_id(evidence[i]) for i in row["ids"] if i in positive}
            trace = dict(**versions, proposition=key, receipt_sha256=row["receipt"],
                         score_sha256=digest(score), support=f'{score["support"]:.4f}',
                         importance=f'{score["importance"]:.4f}', episodes=score["episodes"],
                         direct_episodes=len({e for e in events if e}),
                         selected=key in selected, decision=row["decision"])
            audit["rows"].append(dict(
                **trace, question_id=q["id"] if q else None, form=q["form"] if q else None,
                type=row["kind"], term_id=prop.term,
                # The proposal stays unanswered even when a prerequisite delays it.
                outcome="ask" if q and row["decision"] != "review_only" else "internal",
                relationship=prop.relationship, action=prop.action, basis=row["basis"],
                confidence=row["confidence"], claim_ids=refs, direct_ids=row["ids"],
                requires=row["requires"], comparison_only=row.get("comparison_only", False),
                packet_sha256=row["packet"], unknown_episodes=row["unknown_episodes"],
                # Freeze the exact one-vote feature shares before this Store closes.
                # Local attribution only. Eligibility and a real answer are separate.
                diagnosticity=score["diagnosticity"], feature_credit=scoring._credit(score),
                contributions=[dict(id=v["id"], receipt_sha256=v["receipt"],
                                    path=[e["relation"] for e in v["path"]], mass=v["mass"])
                               for v in score["contributions"]]))
            if key in selected:
                output[key] = dict({k: v for k, v in q.items() if not k.startswith("_")},
                                   ontology_trace=trace)
        return [output[k] for k in selected], audit
