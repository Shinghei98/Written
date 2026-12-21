"""Grade a worker's sealed review without invoking extraction or selection again."""
from collections import defaultdict
from datetime import date
from hashlib import sha256
import json

import claim_review
import conditional_questions
from written_ontology.question_concepts import card_key, question_id
from written_ontology.v1 import evaluation
from written_ontology.v1.claims import digest, Evidence


def evaluate_review(predictions, view, *, owner, version, reference, responses, synthetic,
                    reviews=None, excluded=(), eligible_reviews=(), split="development"):
    """predictions is the original byte string. The caller supplies current owner grants.

    Use the exact saved proposition keys for labels. A claim ID can support several
    propositions. Never transfer an answer across them or infer from a score.
    """
    fingerprint = digest(view)
    if type(synthetic) is not bool or not synthetic and (owner, fingerprint) not in eligible_reviews:
        raise ValueError("Missing approval for this owner's exact review")
    data = json.loads(predictions)
    if data.get("synthetic", False) is not synthetic:
        raise ValueError("Dataset marker differs from the evaluation mode")
    if "outcomes" not in view:
        raise ValueError("Missing worker claim outcomes")
    _, index, _ = claim_review.inventory(data, sha256(predictions).hexdigest(), excluded, review=view)
    records = {}
    for i, r in index.items():
        if (r.get("owner", owner) != owner or r["source"] == "user"
                or any(r.get(flag) for flag in ("hidden", "revoked", "excluded", "deleted",
                                               "synthetic", "historical_only", "ineligible"))):
            raise ValueError("Ineligible observation in frozen input")
        records[i] = Evidence(i, r["source"], r["action"], r["context"],
                              r.get("date") or None, r.get("event") or None)

    audit, routes = view["ontology"], view["outcomes"]
    claims = {c["id"]: c for c in data["claims"] if c["id"] in routes}
    # Reconstruct automatic statuses only when scoring a pre-cold-start snapshot.
    # Today's review display always withholds them, even from a legacy report.
    supported = {claim_review.claim_id(c) for k, c in claims.items()
                 if routes[k] == "infer" and c["kind"] == "interest" and c["confidence"] == "supported"}
    supported.difference_update(claim_review.claim_id(c) for k, c in claims.items()
                                if routes[k] in ("ask", "internal") or c["confidence"] == "tentative")
    rows, bindings = {}, defaultdict(list)
    for rank, r in enumerate(audit["rows"], 1):
        key, refs = r["proposition"], r["claim_ids"]
        if key in rows or not refs or not set(refs) <= claims.keys():
            raise ValueError("Duplicate or unbound proposition")
        direct = {i for c in refs for i in claims[c]["ids"]
                  if records[i].action != "Unverified AI interpretation"}
        if (set(r["direct_ids"]) != direct or len(direct) != len(r["direct_ids"])
                or r.get("inferred") and r["selected"]):
            raise ValueError("Direct evidence differs from reviewed claim")
        if r["selected"]:
            route = "ask"
        elif r["question_id"] is None:
            # A raw annotation is about one exact reviewed record.
            ref, = refs
            route = routes[ref]
        elif "outcome" in r:
            route = r["outcome"]
        elif "inferred" in r:
            route = "infer" if r["inferred"] else "internal"
        else:
            # Legacy rows have no proposal disposition. Never guess from confidence.
            route = None
        rows[key] = dict(kind=r["relationship"], ids=r["direct_ids"], receipt=r["receipt_sha256"],
                         rank=rank, route=route, decision=r["decision"])
        for ref in refs:
            if claims[ref]["kind"] == r["relationship"]:
                bindings[ref].append(key)

    # Preserve untyped or withheld original claims under their own review identity.
    # Only explicitly linked details may inherit a status. They are never owner votes.
    details = {}
    for ref, c in claims.items():
        if c["kind"] not in evaluation.KINDS:
            continue
        if bindings[ref]:
            if len(bindings[ref]) == 1:
                details[ref] = bindings[ref][0]
            continue
        key = details[ref] = digest([owner, claim_review.claim_id(c)])
        row = rows.setdefault(key, dict(kind=c["kind"], ids=[], receipt=None,
                                        route=routes[ref], decision=routes[ref]))
        if row["route"] != routes[ref]:
            raise ValueError("Conflicting decisions for one original claim")
        row["ids"] = sorted(set(row["ids"]).union(c["ids"]))

    questions = view["questions"]
    conditional_questions.visible_questions(questions, {})
    by_id, concepts = {}, set()
    selected = {r["proposition"]: r for r in audit["rows"] if r["selected"]}
    for q in questions:
        trace = q["ontology_trace"]
        key = trace["proposition"]
        r = selected.pop(key, None)
        if (not r or q["id"] != r["question_id"] or q["id"] != question_id(q["question"])
                or card_key(q) in concepts or any(r.get(k) != v for k, v in trace.items())
                or r["claim_ids"] != q["claim_ids"]):
            raise ValueError("Card differs from the selected proposition")
        refs = set(q["claim_ids"] + q.get("inherit_ids", []) + q.get("auto_verify_ids", []))
        if (not refs <= claims.keys() or len(q["evidence_ids"]) != len(set(q["evidence_ids"]))
                or set(q["evidence_ids"]) != {i for c in refs for i in claims[c]["ids"]}):
            raise ValueError("Card citations differ from the worker review")
        parents = [q["requires_yes"]] if "requires_yes" in q else q.get("requires_any_yes", [])
        rows[key].update(card=q["id"], question=q["question"], requires=[by_id[p] for p in parents],
                         skip_if_yes=[by_id[p] for p in q.get("skip_if_yes", [])],
                         tentative=[details[c] for c in q.get("inherit_ids", []) if c in details],
                         verified=[details[c] for c in q.get("auto_verify_ids", []) if c in details
                                   and claim_review.claim_id(claims[c]) in supported])
        by_id[q["id"]] = key
        concepts.add(card_key(q))
    if selected:
        raise ValueError("Selected card missing from the saved order")
    config = dict(version=version, policy=view["version"], model=data["model"], review=fingerprint,
                  input_sha256=digest(index),
                  prediction=view["prediction_sha256"], ontology=audit["ontology_version"],
                  scoring=audit["scoring_version"], selection=audit["selection_version"],
                  weights=audit["weights_sha256"],
                  unmapped=sum(r["route"] is None for r in rows.values()) +
                           sum(len(targets) > 1 for targets in bindings.values()))
    return evaluation.grade(owner, records, rows, list(by_id.values()), config=config,
                            synthetic=synthetic, as_of=date.fromisoformat(audit["as_of"]),
                            reference=reference, responses=responses, reviews=reviews, split=split)
