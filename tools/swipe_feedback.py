"""Join accepted TestFlight responses to the learner under separate study grants.

The operator triggers a fresh rebuild. No automatic enrollment or publication.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import timezone
import json
import os
from pathlib import Path
import re
from uuid import UUID

import card_learning as learning
from learn_cards import load, write, SUFFIX
import swipe_receipts as sr
from written_ontology.v1 import cards


# Resolve the same aliases, explicit edits and resets as the phone BEFORE
# filtering by grant. A newer ineligible answer must not revive a stale one.
# A hide temporarily withholds the whole concept. Restoring leaves the answer
# and its original receipt alone, even across multiple deliveries.
HISTORY = """
select h.user_id, h.import_id, h.question_id, h.question, h.provenance,
       h.concept_key, h.response, h.answered_at, h.edited, h.favourite
  from private.collaborators c
  cross join lateral private.personality_effective_responses_with_strength(c.user_id) h
 where c.user_id=%s and h.user_id=c.user_id and h.recency=1 and not h.hidden
   and h.origin='live' and h.provenance is not null and h.response is not null
   and h.original_answered_at is not null
   and array[h.provenance->>'revision',
             case when h.provenance->>'stage'='preview' then h.provenance->>'receipt' end] && %s::text[]
"""

# Sealed claims and additions were never swipe questions. Keep only references
# to the owner's private review, never a copy of the label or replacement.
REVIEWS = """
select e.user_id, e.claim_id, e.edit_id, e.revision, e.prediction_sha256,
       e.receipt, e.kind, e.operation
  from private.collaborators c
  cross join lateral private.personality_latest_claim_edits(c.user_id) e
  left join lateral private.personality_claim_visibility(c.user_id) v
    on v.claim_key=e.claim_id
 where c.user_id=%s and e.user_id=c.user_id and e.revision=any(%s)
   and left(e.claim_id,1) in ('K','U') and not coalesce(v.hidden,false)
"""


def _access(trace, grant):
    """Only a complete, independently granted selection may enter a study."""
    if (not trace or not trace.get("inventory_sources") or not trace.get("bindings")
            or not trace.get("records") or not isinstance(trace.get("dependencies"), list)
            or trace["stage"] == "preview" and not all(b.get("sources") for b in trace["bindings"])):
        return "invalid_receipt", None, ()
    sources = set(trace["inventory_sources"]) | set(trace["dependencies"])
    sources.update(r["source"] for r in trace["records"])
    for binding in trace["bindings"]:
        sources.update(binding.get("sources", ()))
    if sources & learning.RESTRICTED:
        return "restricted_source", None, ()
    if (not grant or grant.get("collaborator") is not True or grant.get("card_training") is not True
            or grant.get("owner") != trace["owner"] or grant.get("split") not in ("development","evaluation")):
        return "missing_grant", None, ()
    key = trace["revision"]
    inputs = grant.get("inputs", {})
    permit = inputs.get(key)
    # A preview issued before other sources arrived can be an independent
    # training input. Never infer this from its citations or truncate the deck.
    if trace["stage"] == "preview" and trace["receipt"] in inputs:
        key = trace["receipt"]
        preview = inputs[key]
        info = trace.get("ontology", {})
        policy = trace.get("policy", {})
        if (preview.get("preview_revision") != trace["revision"]
                or permit is not None and permit.get("purpose") != "training"
                or info.get("selection_version") != cards.POLICY or info.get("decision") != "ready"
                or policy.get("requires_yes") or policy.get("requires_any_yes") or trace.get("skip_if_yes")
                or set(preview.get("sources", ())) != sources):
            return "unapproved_inventory", None, ()
        permit = preview
    elif permit and "preview_revision" in permit:
        return "unapproved_inventory", None, ()
    status = learning.permit_status(permit, sources)
    if status == "eligible" and grant["split"] == "evaluation":
        status = "held_out"
    return status, key, sources


def training_status(trace, grant):
    """Classify an already verified receipt. This never reads or fits answers."""
    return _access(trace, grant)[0]


def answer_version(receipt, answered_at, favourite=False):
    """Bind an effective edit time without keeping the time or vote in a manifest."""
    if answered_at.tzinfo is None:
        raise ValueError("Missing answer time zone")
    parts = [receipt, answered_at.astimezone(timezone.utc).isoformat()]
    return sr.digest(parts + (["favourite"] if favourite else []))


def project(row, person, grant, *, exclusions=None):
    owner, batch, qid, text, trace, concept, answer, at, edited, favourite = row
    sr.verify(trace, grant["owner"], batch, qid, text)
    if str(owner) != grant["owner"] or not concept or answer not in ("yes","no","neutral"):
        raise ValueError("Unverified TestFlight answer")
    status, key, sources = _access(trace, grant)
    if status not in ("eligible", "held_out"):
        if exclusions is not None:
            exclusions[status] += 1
        return None
    episodes = {r["event_sha256"] for r in trace["records"] if r["event_sha256"]}
    # A signed live response is a single reachable node. Never generate
    # additional labels for related details or recreate a parent's response.
    card = dict(id=qid, concept=concept, intent=trace["intent"], category="testflight",
                family="testflight", dimensions=dict.fromkeys(learning.DIMENSIONS,"unknown"),
                events=len(episodes) or None, evidence=trace["receipt"])
    if "ontology" in trace:
        # An attached detail and an indirect path can both add records to
        # the history. Neither makes a second direct choice by this person.
        card["events"] = trace["ontology"]["direct_episodes"] or None
        if "strength" in trace:
            card["strength"] = trace["strength"]
    if "ontology" in trace or "topic_pair" in trace:
        card["source_families"] = len({sr.sol_recall.family(r["source"]) for r in trace["records"]})
    policy = trace.get("policy", {})
    if policy.get("policy_version") in learning.LIVE_POLICIES and "dimensions" in trace:
        kind = policy["category"]
        if (trace.get("selection") != policy["policy_version"]
                or not learning.valid_intent(kind, trace["intent"], policy)):
            raise ValueError("Invalid live policy features")
        card.update(policy_version=policy["policy_version"], family=kind, dimensions=trace["dimensions"])
    if "topic_pair" in trace:
        if (card["family"] != "topic" or not sr._hash(trace.get("pair_snapshot")) or trace.get("skip_if_yes")
                or policy.get("requires_yes") or policy.get("requires_any_yes")):
            raise ValueError("Gated or unreviewed topic pair")
        # Preview and sealed responses have separate individual receipts.
        # Count a joint outcome only within the same participant and delivery.
        card.update(topic_pair=trace["topic_pair"],
                    pair_delivery=sr.digest([str(batch), trace["revision"], trace["implementation"],
                                             trace["stage"], trace.get("deck_sha256"),
                                             trace["pair_snapshot"]]),
                    reported=trace["counts"]["actions"].get("said", 0) > 0)
    deck = dict(version=trace["schema"], fingerprint=key, sources=sorted(sources),
                model=trace["model"], implementation=trace["implementation"], cards=[card])
    if key == trace["receipt"]:
        deck["preview_revision"] = trace["revision"]
    run = learning.freeze(deck, person, str(batch), split=grant["split"])
    # All joins happen in memory. Never project question or source text into training.
    return run, dict(receipt=run["receipt"], participant=person, import_id=str(batch),
                     question_id=qid, concept_key=concept, origin="edit" if edited else "live",
                     response=answer, favourite=favourite, answered_at=at.isoformat())


def participants(roster, split, *, previews=False, exclusions=None):
    owners, inventories = set(), {}
    for person, grant in roster.items():
        owner = UUID(grant["owner"])
        if owner in owners or grant["split"] not in ("development","evaluation"):
            raise ValueError("Duplicate account or invalid study split")
        owners.add(owner)
        inputs = grant.get("inputs", {})
        if grant.get("collaborator") is not True or grant.get("card_training") is not True or not inputs:
            if exclusions is not None and grant["split"] == split:
                exclusions["missing_grant"] += 1
            continue
        revisions = []
        for key, permit in inputs.items():
            if "preview_revision" in permit and not previews:
                continue
            revision = permit.get("preview_revision", key)
            if not sr._hash(revision) or not sr._hash(key):
                raise ValueError("Invalid study fingerprint")
            status = learning.permit_status(permit, permit.get("sources", ()))
            if revision in inputs and inputs[revision].get("purpose") != "training":
                status = "missing_grant"
            if status != "eligible":
                if exclusions is not None and grant["split"] == split:
                    exclusions[status] += 1
                continue
            if inventories.setdefault(revision, person) != person:
                raise ValueError("Same evidence inventory assigned to multiple participants")
            revisions.append(key)
        if revisions and grant["split"] == split:
            yield person, grant, owner, revisions


def collect(db, roster, split, *, answer_versions=None):
    runs, votes, latest = [], [], {}
    excluded_inputs, excluded_responses = Counter(), Counter()
    for person, grant, owner, revisions in participants(roster, split, previews=True, exclusions=excluded_inputs):
        for row in db.execute(HISTORY, (owner, revisions)):
            pair = project(row, person, grant, exclusions=excluded_responses)
            if pair:
                runs.append(pair[0])
                votes.append(pair[1])
                if answer_versions is not None:
                    k, stamp = pair[0]["receipt"], row[7]
                    latest[k] = max(stamp, latest.get(k, stamp))
    labels, counts = learning.collect(runs,votes,roster,split=split)
    # These are accepted receipts. Never infer exposure for unanswered cards.
    counts["eligible_responses"] = counts.pop("eligible_cards")
    counts.update(excluded_grants=dict(excluded_inputs), excluded_responses=dict(excluded_responses),
                  effective_labels=len(labels))
    if answer_versions is not None:
        for label in labels:
            receipt = label["card"]["evidence"]
            answer_versions[receipt] = answer_version(receipt, latest[label["receipt"]], label["favourite"])
    return labels, counts


def claim_reviews(db, roster, split):
    """Separate, participant-scoped discovery gaps and explicit prediction reviews.

    Only a yes/no about a sealed prediction belongs in the confirmation rate.
    A correction can merely refine it. The edit ID resolves both the original
    and the person's replacement in the private ledger. A revised addition
    remains one unprompted self-report, never a delivered prediction.
    """
    private, totals = {}, Counter()
    for person, _, owner, revisions in participants(roster, split):
        latest = {}
        for row in db.execute(REVIEWS, (owner, revisions)):
            account, claim, edit, revision, prediction, receipt, kind, operation = row
            if (account != owner or revision not in revisions or not sr._hash(revision)
                    or not re.fullmatch("[KU][0-9a-f]{32}", claim)
                    or kind not in ("interest", "experience", "other")):
                raise ValueError("Unverified claim review")
            item = dict(edit_id=str(UUID(str(edit))), revision=revision, kind=kind)
            if claim.startswith("U"):
                if receipt is not None or operation not in ("add", "correct", "reset"):
                    raise ValueError("Invalid self-report")
                item.update(signal="addition", source="self_report")
                if prediction is not None:
                    if not sr._hash(prediction):
                        raise ValueError("Invalid comparison snapshot")
                    item["compare_to_prediction_sha256"] = prediction
            else:
                if (not sr._hash(receipt) or not sr._hash(prediction)
                        or operation not in ("yes", "no", "neutral", "correct", "reset")):
                    raise ValueError("Invalid prediction review")
                if operation == "reset":
                    continue
                item.update(original=dict(receipt=receipt, prediction_sha256=prediction))
                if operation == "correct":
                    item.update(signal="correction", source="self_report")
                else:
                    item.update(signal=operation, source="prediction_review")
            if latest.setdefault(claim, item) != item:
                raise ValueError("Conflicting current claim reviews")
        if latest:
            if split == "development":
                private[person] = latest
            totals.update(x["signal"] for x in latest.values())
    judged = totals["yes"] + totals["no"]
    return private, dict(signals=dict(totals), judged=judged,
                         confirmation_rate=totals["yes"] / judged if judged else None)


def rebuild(db, folder, evaluate_sha=None):
    roster = load(folder/("roster"+SUFFIX))
    manifest = dict(answer_versions={})
    labels, counts = collect(db, roster, "development", answer_versions=manifest["answer_versions"])
    candidate = learning.train(labels, manifest=manifest)
    manifest.update(sha256=candidate["sha256"], version=candidate["version"])
    path = folder/("testflight-candidate"+SUFFIX)
    if evaluate_sha is not None:
        if candidate["sha256"] != evaluate_sha or load(path) != candidate:
            raise ValueError("Changed development inputs or candidate")
        test, counts = collect(db, roster, "evaluation")
        _, counts["claim_reviews"] = claim_reviews(db, roster, "evaluation")
        return dict(sha256=evaluate_sha, coverage=counts, held_out=learning.evaluate(candidate,test))
    private, counts["claim_reviews"] = claim_reviews(db, roster, "development")
    write(folder/("testflight-claim-reviews"+SUFFIX), private)
    write(path, candidate)
    write(folder/("testflight-manifest"+SUFFIX), manifest)
    return dict(sha256=candidate["sha256"], version=candidate["version"], coverage=counts,
                tasks={k:{f:h[f] for f in ("people","labels","fitted_labels")}
                       for k,h in candidate["heads"].items()})


if __name__ == "__main__":
    import personality_worker as worker
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study",type=Path)
    parser.add_argument("--evaluate-sha")
    args = parser.parse_args()
    try:
        project_ref = (Path(__file__).resolve().parents[1]/"supabase/.temp/project-ref").read_text().strip()
        with worker.database(project_ref) as db:
            db.execute("set transaction isolation level repeatable read, read only")
            result = rebuild(db,args.study,args.evaluate_sha)
    except Exception as exc:
        parser.exit(1, "Feedback rebuild failed (" + type(exc).__name__ + "). Check the authorized study.\n")
    print(json.dumps(result,indent=2))
