"""One publication for a completed global investigation."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from psycopg.types.json import Jsonb
from written_ontology.question_concepts import translated_keys
from written_ontology.sol_recall import DIRECT, _check_investigation
import live_card_policy as policy
import music_questions
import sol_workload as workload
import swipe_receipts as sr
import topic_taxonomy as taxonomy
from written_ontology.sol_pipeline import MODEL
from written_ontology.v1.cards import POLICY as SELECTION

VERSION = policy.VERSION


def require(valid):
    if not valid:
        raise ValueError("Unverified question policy or evidence")


def validate(cards):
    """Never fall back to a model's raw proposal, even on an older database."""
    seen, concepts = set(), set()
    investigation = None
    by_id = {c["id"]: c["_trace"] for c in cards}
    for card in cards:
        trace = card["_trace"]
        rule = trace["policy"]
        require(rule["category"] != "genre")
        require(trace.get("stage") == "sealed"
                and not any({"_refresh", "additional_reviews"}.intersection(entry) for entry in (card, trace))
                and not {"inherit_ids", "auto_verify_ids"}.intersection(rule))
        require("ontology" in trace and card.get("ontology_trace", trace["ontology"]) == trace["ontology"])
        require(trace["ontology"].get("selection_version") == SELECTION
                and not card.get("skip_if_yes") and not trace.get("skip_if_yes"))
        sr._verify_ontology(trace["ontology"], trace["records"])
        require(card.get("intent", trace["intent"]) == trace["intent"]
                and card.get("category", rule["category"]) == rule["category"]
                and all(card.get(k) == rule.get(k) for k in ("requires_yes","requires_any_yes","artist_type")
                        if "form" in card or k in card))
        if play_id := sr._verify_game(trace, card["question"]):
            play = by_id.get(play_id)
            require(play and rule.get("requires_yes") == play_id
                    and play["policy"]["category"] == "game" and play["intent"] == "game_experience"
                    and play["ontology"]["proposition"] != trace["ontology"]["proposition"])
        # Study pairs deliberately remove a prerequisite. Never publish one,
        # including an operator refresh.
        require(all(not {"topic_pair", "pair_snapshot", "comparison_only"}.intersection(item)
                    for item in (card, trace, rule)))
        if rule["category"] == "topic" and trace["ontology"]["decision"] == "conditional":
            require(rule.get("requires_yes"))
        require(card.get("public_name",trace.get("public_name")) == trace.get("public_name"))
        key = sr.card_key(card)
        require(rule["policy_version"] == trace["selection"] == VERSION
                and trace["implementation"] == sr.IMPLEMENTATION
                and trace["model"] == MODEL
                and trace["question_id"] == card["id"] == sr.question_id(card["question"])
                and key not in concepts and card["id"] not in seen
                and trace["strength"] in {"weak", "moderate", "strong"}
                and set(trace["dimensions"]) == set(taxonomy.DIMENSIONS)
                and set(trace["dimensions"].values()) <= set(taxonomy.LEVELS)
                and all(sr._hash(trace[k]) for k in ("request_sha256","response_sha256")))
        pair = trace["request_sha256"], trace["response_sha256"]
        require(investigation is None or investigation == pair)
        investigation = pair
        require("requires_any_yes" not in rule and "requires_any_yes" not in card)
        if "requires_yes" in rule:
            require(rule["requires_yes"] in seen)
        if rule["category"] == "artist":
            require(rule.get("artist_type") in ("group", "solo") and "requires_yes" not in rule)
        seen.add(card["id"])
        concepts.add(key)


def _review(data, cache, guard, excluded=(), *, owner=None, before_local_record=None, scope_votes=(), directory=None):
    cache = Path(cache)
    cache.mkdir(mode=0o700, exist_ok=True, parents=True)
    require(not cache.is_symlink() and not cache.stat().st_mode & 0o077)
    result = policy.select(data, excluded=excluded, owner=owner, scope_votes=scope_votes, directory=directory)
    styles = {r["question_id"]: r["direct_ids"] for r in result["ontology"]["rows"]
              if r.get("form") == "genre" and r["decision"] == "review_only"}
    # Rank the globally supported candidates from this snapshot alone.
    music_questions.arrange(result["questions"], data["evidence"], {},
                            session=sr.digest([str(owner), sr.IMPLEMENTATION]), styles=styles)
    result = _record(result, cache, before_local_record or guard)
    workload.routing(data, result)
    return result


def _record(result, cache, guard):
    require(result["version"] == VERSION)
    guard()
    # The full receipt stays in private storage. Keep one immutable, label-free
    # attribution per selected score. A model proposal
    # alone is never a swipe or a training grant.
    for row in result["ontology"]["rows"]:
        if not row["selected"]:
            continue
        require(not row.get("comparison_only") and sr._hash(row["score_sha256"]))
        path = cache / ("score-" + row["score_sha256"] + ".json")
        snapshot = {k:row[k] for k in ("proposition","packet_sha256","weights_sha256",
                                       "receipt_sha256","score_sha256","feature_credit")}
        if path.exists():
            require(not path.is_symlink() and json.loads(path.read_bytes()) == snapshot)
            continue
        with NamedTemporaryFile("w", dir=cache, delete=False) as temp:
            json.dump(snapshot, temp, allow_nan=False, sort_keys=True)
        os.replace(temp.name, path)
    return result


def _links(q, claims):
    keys = list(dict.fromkeys(q["claim_ids"]))
    require(q["claim_ids"] and set(keys) <= claims.keys())
    ids = {i for k in keys for i in claims[k]["ids"]}
    require(ids and ids == set(q["evidence_ids"]) and len(ids) == len(q["evidence_ids"]))
    return keys


def _attach(q, trace):
    if "music_rank" in q:
        trace["music_rank"] = q["music_rank"]
    if "structure" in q:
        trace["structure"] = q["structure"]
    if "public_name" in q:
        trace["public_name"] = q["public_name"]
    rule = dict(policy_version=VERSION, category=q["category"])
    for k in ("requires_yes","requires_any_yes","artist_type"):
        if q.get(k):
            rule[k] = q[k]
    trace.update({k:q[k] for k in ("request_sha256","response_sha256","dimensions","strength","counts")})
    trace.update(selection=VERSION, policy=rule, ontology=q["ontology_trace"])
    return dict(q, _trace=trace)


def remember_public_names(db, owner, delivery):
    """Within the accepted publication, reconcile old answer spellings in bulk.
    The original text, tap tokens, response history and signed receipts stay intact."""
    targets = {}
    for card in delivery:
        name = card["provenance"].get("public_name")
        if not name:
            continue
        for old in translated_keys(card["question"],name):
            targets.setdefault(old,set()).add(card["concept_key"])
    changes = {old:next(iter(keys)) for old,keys in targets.items() if len(keys)==1 and old not in keys}
    if changes:
        db.execute("""
            update private.personality_concept_aliases a set concept_key=t.value
              from jsonb_each_text(%s::jsonb) t
             where a.user_id=%s and a.concept_key=t.key and a.concept_key<>t.value
        """, (Jsonb(changes),owner))


def sealed(raw, digest, cache, guard, excluded, stage="sealed", *, owner=None, before_local_record=None,
           scope_votes=(), directory=None):
    require(stage == "sealed" and sha256(raw).hexdigest() == digest)
    report = json.loads(raw)
    require(report["model"] == MODEL and report.get("review_mode") == DIRECT)
    investigation = report.get("investigation")
    _check_investigation(investigation)
    result = _review(report, cache, guard, excluded, owner=owner, before_local_record=before_local_record,
                     scope_votes=scope_votes, directory=directory)
    pair = investigation["request"], investigation["response"]
    for q in result["questions"]:
        # Pooled claims still point to the same single response.
        require((q["request_sha256"], q["response_sha256"]) == pair)
    view = dict(version=VERSION, prediction_sha256=digest, excluded_evidence_ids=sorted(excluded),
                questions=result["questions"], ontology=result["ontology"])
    if "outcomes" in result:
        view["outcomes"] = result["outcomes"]
    if result.get("places"):
        view["places"] = result["places"]
    decision = sr.digest(view)
    index = {r["id"]:r for r in report["evidence"]}
    # A merged library entry has two permission dependencies but one vote.
    sources = sorted({r["source"] for r in index.values()} |
                     {r["mirror"]["source"] for r in index.values() if r.get("mirror")})
    claims = {c["id"]:c for c in report["claims"]}
    output = []
    for q in result["questions"]:
        require(set(q["evidence_ids"]).isdisjoint(excluded))
        links = [sr._binding(dict(candidate=claims[k].get("draft_key", k), claim_id=k),
                             index, claims[k]["ids"]) for k in _links(q, claims)]
        trace = sr._trace(q, links, stage=stage, model=MODEL, inventory_sources=sources,
                          implementation=sr.IMPLEMENTATION, deck_sha256=decision,
                          prediction_sha256=digest)
        output.append(_attach(q, trace))
    validate(output)
    return output, view
