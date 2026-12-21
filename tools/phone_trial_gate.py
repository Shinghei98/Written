"""Owner-only, read-only checks before a fresh phone trial and before handoff.

At handoff every sealed receipt must trace to the same global investigation
and to the trial's new, isolated review cache.
"""
from pathlib import Path

import swipe_receipts as receipts
from run_sol_analysis import DIRECT
from written_ontology.sol_pipeline import MODEL
from written_ontology.v1.cards import POLICY

FIRST_DECK_MINIMUM = 30


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(db, owner):
    return db.execute("""
        select q.import_id::text,q.question_id,q.question,q.provenance
          from private.personality_questions q
         where q.user_id=%s and q.answer is null and q.neutral_at is null
    """, (owner,)).fetchall()


def before_start(db, owner, cache):
    """Stop even for hidden, deferred or gated leftovers. Retain answer history."""
    path = Path(cache)
    check(not path.is_symlink() and (not path.exists() or
          path.is_dir() and not any(path.iterdir())), "Use a new empty trial cache")
    check(not inventory(db, owner), "Prior pending questions")
    check(not db.execute("""
        select 1 from private.personality_jobs where user_id=%s and completed_at is null
    """, (owner,)).fetchone(), "An earlier job is pending")


def validate_review(proof, fresh):
    check(proof.get("stage") == "sealed" and proof.get("model") == MODEL
          and proof.get("implementation") == receipts.IMPLEMENTATION
          and (proof.get("ontology") or {}).get("selection_version") == POLICY
          and proof.get("structure") and "_refresh" not in proof,
          "Expected a sealed question from this implementation with structural review")
    pair = proof.get("request_sha256"), proof.get("response_sha256")
    check("additional_reviews" not in proof and len(fresh) == 1 and fresh.get(pair) == "global",
          "Expected one verified global investigation generated in this trial")
    return pair


def before_handoff(db, owner, import_id, verified_reviews, *, previous_import):
    """Use review pairs from the authenticated cold cache, never from the deck."""
    check(str(import_id) != str(previous_import), "A fresh connection is required")
    pending = inventory(db, owner)
    decks = set()
    for batch, qid, text, proof in pending:
        check(batch == str(import_id), "An earlier import can still deliver questions")
        receipts.verify(proof, owner, import_id, qid, text)
        investigation = validate_review(proof, verified_reviews)
        decks.add((proof["revision"], proof["prediction_sha256"], proof["deck_sha256"], investigation))
    check(len(decks) == 1, "Expected one complete sealed deck")
    # The same server function used for submission resolves all aliases,
    # effective answers, deferrals and prerequisite gates.
    available = db.execute("""
        select c.question_id, c.concept, exists(
            select from private.personality_effective_responses(%s) h
             where h.recency=1 and h.concept_key=c.concept)
          from private.personality_policy_cards(%s,%s) c where c.show_card
    """, (owner,owner,import_id)).fetchall()
    ids = {qid for _,qid,_,_ in pending}
    check(all(qid in ids and concept and not answered for qid,concept,answered in available),
          "An available card is old or already answered")
    check(len({concept for _,concept,_ in available}) == len(available), "Duplicate concepts")
    db.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(owner),))
    db.execute("set local role authenticated")
    try:
        visible = db.execute("select count(*) from api.personality_questions(%s)",
                             (import_id,)).fetchone()[0]
    finally:
        db.execute("reset role")
    check(visible == len(available) and visible >= FIRST_DECK_MINIMUM,
          "A fresh phone trial requires 30 distinct verified playable cards")
    return visible


def fresh_reviews(session):
    """Session._get authenticates each cached response under this owner's key."""
    check(session.ontology == DIRECT, "Trial requires the current reader")
    pairs = {}
    for f in session.root.glob("*.json"):
        result = session._get(f.name)
        if (not isinstance(result, dict) or result.get("model") != MODEL
                or result.get("ontology") != DIRECT or result.get("task") != "fusion"
                or not receipts._hash(result.get("request"))):
            continue
        raw = result.get("response", {})
        if not isinstance(raw, dict) or receipts.digest(raw) != result.get("response_sha256"):
            continue
        pair = result["request"], result["response_sha256"]
        if set(raw) == {"findings"} and isinstance(raw["findings"], list):
            pairs[pair] = "global"
    return pairs
