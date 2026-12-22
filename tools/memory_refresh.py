"""Append eligible Memories from a checked replay without republishing the running deck."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from psycopg.types.json import Jsonb

import claim_review
import live_card_policy
from prepare_internal_recall import _bytes
from publish_personality_result import verified_proof
from refresh_personality_deck import prior_exclusions
from written_ontology import public_names, question_concepts, sol_recall


@dataclass(frozen=True)
class Refresh:
    owner: str
    import_id: str
    deck_digest: str
    memory_digest: str
    claims: list
    origins: dict
    equivalents: tuple = ()


def _snapshot(folder, owner, key):
    proof = verified_proof(folder/"run", owner, key)
    freeze = json.loads(_bytes(folder/"sealed"/"freeze.json"))
    raw = _bytes(folder/"sealed"/"predictions.json")
    data = json.loads(raw)
    digest = sha256(raw).hexdigest()
    if freeze["inputs"] != proof or freeze["prediction_sha256"] != digest:
        raise ValueError("Mismatched sealed report")
    sol_recall.require_direct_report(data)
    _, (_, _, eligibility) = sol_recall.check_verification(folder/"run")
    investigation = json.loads(_bytes(folder/"run"/"fusion"/"extra.json"))
    if (eligibility != data["eligibility"] or
            data["investigation"] != {k:investigation[k] for k in ("request","response")}):
        raise ValueError("Mismatched investigation records")
    return proof, data, digest


def prepare(original_folder, replay_folder, *, directory):
    """Project eligible claims at their sealed strength on exactly the original ledger."""
    original, replay = Path(original_folder), Path(replay_folder)
    scope = json.loads(_bytes(original.parent/"scope.json"))
    old_proof, old, deck = _snapshot(original, scope["owner_id"], original.parent/"owner.key")
    proof, data, digest = _snapshot(replay, scope["owner_id"], original.parent/"owner.key")
    if proof != old_proof or data["evidence"] != old["evidence"]:
        raise ValueError("Memories replay changed its evidence")
    excluded = prior_exclusions(original, deck)
    view = live_card_policy.select(data, owner=scope["owner_id"], excluded=excluded, directory=directory)
    view.update(prediction_sha256=digest, excluded_evidence_ids=sorted(excluded))
    claims, _, _ = claim_review.inventory(data, digest, excluded, review=view)
    eligible = [c for c in data["claims"] if view["outcomes"].get(c["id"]) in {"internal","infer","ask"}]
    correction_ids = claim_review._correction_ids(eligible, view)
    origins = {}
    for c in eligible:
        claim_key = correction_ids.get(c["id"]) or claim_review.claim_id(c)
        origins.setdefault(claim_key, []).append(c)
    reviewed = replay/"memory-equivalents.json"
    equivalents = ()
    if reviewed.is_file():
        manifest = json.loads(_bytes(reviewed))
        if (manifest["deck_digest"],manifest["memory_digest"]) != (deck,digest):
            raise ValueError("Equivalent claims belong to a different run")
        equivalents = tuple(manifest["pairs"])
    return Refresh(str(scope["owner_id"]), str(proof["chatgpt_import_id"]), deck, digest, claims, origins, equivalents)


def _keys(kind, label):
    name = public_names.pair(label)
    variants = name.variants() if name else (label,)
    return {(kind, public_names.key(v)) for v in variants}


def _lock_completed_deck(db, owner, job, refresh):
    if (str(owner), str(job["import_id"])) != (refresh.owner, refresh.import_id):
        raise ValueError("Wrong Personality import")
    # Same owner lock as swiping, hiding, editing and normal job completion.
    db.execute("select source from public.source_connections where user_id=%s and source='chatgpt' for update", (owner,))
    binding = (owner, job["import_id"], job["revision"], refresh.deck_digest)
    current = db.execute("""
        select private.current_personality_writer() and private.profile_test_eligible(%s) and exists (
            select from private.personality_claim_reports r
            join private.personality_jobs j using(user_id,import_id,revision)
            cross join lateral private.personality_question_scope(r.user_id,r.import_id) s
            where (r.user_id,r.import_id,r.revision,r.prediction_sha256)=(%s,%s,%s,%s)
            and r.selection_version=private.personality_card_selection()
            and j.completed_at is not null and (s.input_revision,s.fingerprint)=(r.revision,r.prediction_sha256))
        """, (owner,*binding)).fetchone()
    if current != (True,):
        raise ValueError("The authorized completed deck changed")


def publish(db, owner, job, refresh):
    """Inside the worker's checked source transaction; inserts only, safe to retry."""
    _lock_completed_deck(db, owner, job, refresh)
    seen = set()
    existing_ids = set()
    existing_receipts = set()
    for cid,kind,label,receipt in db.execute("""
        select claim_id,kind,label,receipt from private.personality_claims where user_id=%s
        union select claim_id,kind,label,null from private.personality_claim_edits where user_id=%s
        union select claim_id,kind,value,null from private.personality_claim_edits
              where user_id=%s and operation='correct'
        """, (owner,owner,owner)):
        existing_ids.add(cid)
        seen.update(_keys(kind,label))
        if receipt:
            existing_receipts.add((cid,receipt,kind))
    equivalents = {(p["new_id"],p["new_receipt"]):(p["original_id"],p["original_receipt"]) for p in refresh.equivalents}
    for question, in db.execute("""
        select question from private.personality_questions where user_id=%s
        union select question from private.personality_response_history where user_id=%s and question is not null
        """, (owner,owner)):
        relation, subject = question_concepts.proposition(question)
        if relation == "preference":
            seen.update(_keys("interest",subject))
        elif relation == "experience/watched":
            seen.update(_keys("experience",subject))
    ordinal = db.execute("select coalesce(max(ordinal),0) from private.personality_claims where user_id=%s",
                         (owner,)).fetchone()[0]
    added = []
    for c in refresh.claims:
        identity = _keys(c["kind"],c["label"])
        equivalent = equivalents.get((c["id"],c["receipt"]))
        if (c["id"] in existing_ids or not identity.isdisjoint(seen)
                or equivalent and (*equivalent,c["kind"]) in existing_receipts):
            continue
        ordinal += 1
        db.execute("""
            insert into private.personality_claims
            (user_id,claim_id,ordinal,kind,label,reason,confidence,receipt,model,evidence_ids,evidence,
             memory_lists,evidence_score,memory_report_sha256)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,private.personality_evidence_ids(%s),%s,%s,%s,%s)
            """, (owner,c["id"],ordinal,c["kind"],c["label"],c["reason"],c["confidence"],c["receipt"],
                  c["model"],Jsonb(c["evidence"]),Jsonb(c["evidence"]),Jsonb(c.get("memory_lists", [])),
                  c.get("evidence_score"),refresh.memory_digest))
        seen.update(identity)
        existing_ids.add(c["id"])
        added.append(c)
    return added


def prune_equivalents(db, owner, job, refresh):
    """Undo only unedited append receipts explicitly reviewed against preserved claims."""
    _lock_completed_deck(db, owner, job, refresh)
    incoming = {c["id"]: c for c in refresh.claims}
    removed = []
    for match in refresh.equivalents:
        c = incoming[match["new_id"]]
        old = match["original_id"]
        if old == c["id"] or c["receipt"] != match["new_receipt"]:
            raise ValueError("Mismatched refresh receipt")
        deleted = db.execute("""
            delete from private.personality_claims n using private.personality_claims o
             where n.user_id=%s and o.user_id=n.user_id and n.kind=o.kind
               and (n.claim_id,n.receipt,n.memory_report_sha256)=(%s,%s,%s)
               and (o.claim_id,o.receipt)=(%s,%s) and o.memory_report_sha256 is null
               and n.evidence_ids && o.evidence_ids
               and not exists (select from private.personality_claim_edits e
                               where e.user_id=n.user_id and (e.claim_id=n.claim_id or e.receipt=n.receipt))
             returning n.claim_id
            """, (owner,c["id"],c["receipt"],refresh.memory_digest,old,match["original_receipt"])).fetchone()
        if deleted:
            removed.append(deleted[0])
    return removed
