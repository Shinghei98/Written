"""Append eligible Memories from a checked replay without republishing the running deck."""
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from psycopg.types.json import Jsonb

import claim_review
import live_card_policy
import memory_lists
from prepare_internal_recall import _bytes
from publish_personality_result import verified_proof
from refresh_personality_deck import prior_exclusions
from written_ontology import public_names, question_concepts, sol_recall
from written_ontology.v1 import memory_terms
from written_ontology.v1.claims import Proposition, alias_key


@dataclass(frozen=True)
class CompletedDeck:
    owner: str
    import_id: str
    deck_digest: str


@dataclass(frozen=True)
class Refresh(CompletedDeck):
    memory_digest: str
    claims: list
    origins: dict
    equivalents: tuple = ()
    previous_propositions: dict = field(default_factory=dict)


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


def _proposition(owner, claim, origins):
    """Recover the same scoped subject and action used by a signed swipe or edit."""
    if not claim.get("term_id") or claim.get("term_action") is None:
        return None
    subjects = set()
    for origin in origins:
        tag = memory_terms.claim_tag(origin)
        if not tag or (tag["relationship"],tag["action"]) != (claim["kind"],claim["term_action"]):
            return None
        # A Work's heading can be a franchise. Reconstruct the key of the
        # scoped title, with the same permitted translations as the projection.
        subjects.add(origin.get("_subject_id", memory_terms.term_id(tag["type"],tag["term"])))
    if not origins and alias_key(claim["label"]) == alias_key(claim["term_label"]):
        subjects.add(claim["term_id"])
    if len(subjects) != 1 or None in subjects:
        return None
    subject, = subjects
    return ("K" + Proposition(subject,claim["kind"],claim["term_action"]).key(owner)[:32],
            _roles(claim.get("memory_lists", ())))


def _roles(lists):
    return tuple(role for role in ("performers","composers") if memory_lists.SECTIONS[role] in lists)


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
    origins = {}
    claims, _, _ = claim_review.inventory(data, digest, excluded, review=view, origin_rows=origins)
    previous = {}
    old_view = original/"reviewed-deck.json"
    if old_view.is_file():
        reviewed = json.loads(_bytes(old_view))
        if "outcomes" in reviewed:
            historical_origins = {}
            historical, _, _ = claim_review.inventory(old, deck, excluded, review=reviewed, origin_rows=historical_origins)
            for c in historical:
                key = _proposition(str(scope["owner_id"]), c, historical_origins[c["id"]])
                if key:
                    previous[c["id"],c["receipt"],deck] = key
    reviewed = replay/"memory-equivalents.json"
    equivalents = ()
    if reviewed.is_file():
        manifest = json.loads(_bytes(reviewed))
        if (manifest["deck_digest"],manifest["memory_digest"]) != (deck,digest):
            raise ValueError("Equivalent claims belong to a different run")
        equivalents = tuple(manifest["pairs"])
    return Refresh(str(scope["owner_id"]), str(proof["chatgpt_import_id"]), deck, digest,
                   claims, origins, equivalents, previous)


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
    scoped = set()
    propositions = set()
    existing_ids = set()
    existing_receipts = set()
    for cid,kind,label,receipt,term,action,report,lists,is_claim in db.execute("""
        select claim_id,kind,label,receipt,term_id,term_action,coalesce(memory_report_sha256,%s),memory_lists,true
              from private.personality_claims where user_id=%s
        union select claim_id,kind,label,receipt,null,null,prediction_sha256,'[]'::jsonb,false
              from private.personality_claim_edits where user_id=%s
        union select claim_id,kind,value,null,null,null,null,'[]'::jsonb,false from private.personality_claim_edits
              where user_id=%s and operation='correct'
        """, (refresh.deck_digest,owner,owner,owner)):
        existing_ids.add(cid)
        previous = refresh.previous_propositions.get((cid,receipt,report))
        if previous:
            propositions.add((previous[0],_roles(lists)) if is_claim and lists else previous)
        labels = _keys(kind,label)
        seen.update(labels)
        if term and action is not None and not previous:
            scoped.add((term,kind,action,_roles(lists),alias_key(label)))
        if receipt and is_claim:
            existing_receipts.add((cid,receipt,kind))
    equivalents = {(p["new_id"],p["new_receipt"]):(p["original_id"],p["original_receipt"]) for p in refresh.equivalents}
    for question,proposition in db.execute("""
        select question,provenance#>>'{ontology,proposition}' from private.personality_questions where user_id=%s
        union select question,provenance#>>'{ontology,proposition}' from private.personality_response_history
            where user_id=%s and question is not null
        """, (owner,owner)):
        if proposition:
            existing_ids.add("K"+proposition[:32])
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
        origins = refresh.origins.get(c["id"], ())
        proposition = _proposition(str(owner), c, origins)
        # The same Work can have several scoped titles and distinct actions.
        # A legacy claim without that scope retains the older label match.
        term, action = c.get("term_id"), c.get("term_action")
        labels = {alias_key(c["label"])}
        if origins and proposition:
            labels = {alias_key(origin["ontology"]["term"]) for origin in origins}
        targets = {(term,c["kind"],action,_roles(c.get("memory_lists",())),label) for label in labels}
        equivalent = equivalents.get((c["id"],c["receipt"]))
        typed = term and action is not None
        repeated = not targets.isdisjoint(scoped) if typed else not identity.isdisjoint(seen)
        if origins and typed and not proposition:
            repeated = False
        historical = proposition and (proposition in propositions or not proposition[1] and proposition[0] in existing_ids)
        if (c["id"] in existing_ids or historical or repeated
                or equivalent and (*equivalent,c["kind"]) in existing_receipts):
            continue
        ordinal += 1
        db.execute("""
            insert into private.personality_claims
            (user_id,claim_id,ordinal,kind,label,reason,confidence,receipt,model,evidence_ids,evidence,
             term_id,term_label,term_action,memory_lists,evidence_score,memory_report_sha256)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,private.personality_evidence_ids(%s),%s,%s,%s,%s,%s,%s,%s)
            """, (owner,c["id"],ordinal,c["kind"],c["label"],c["reason"],c["confidence"],c["receipt"],
                  c["model"],Jsonb(c["evidence"]),Jsonb(c["evidence"]),term,c.get("term_label"),action,
                  Jsonb(c.get("memory_lists", [])),
                  c.get("evidence_score"),refresh.memory_digest))
        seen.update(identity)
        if not origins:
            scoped.update(targets)
        existing_ids.add(c["id"])
        if proposition:
            propositions.add(proposition)
        added.append(c)
    return added


def backfill_terms(db, owner, job, manifest):
    """Attach the checked replay's term metadata inside the authorized worker transaction."""
    binding = CompletedDeck(manifest["owner"], manifest["import_id"], manifest["deck_digest"])
    _lock_completed_deck(db, owner, job, binding)
    rows = []
    ids = set()
    for term in manifest["terms"]:
        for claim in term["claims"]:
            cid = claim["claim_id"]
            if cid in ids or not term["term_id"] or not term["term_label"]:
                raise ValueError("Ambiguous term replay")
            ids.add(cid)
            rows.append({**{k: claim[k] for k in (
                "claim_id","receipt","report_sha256","kind","label","evidence_ids","term_action")},
                "term_id":term["term_id"],"term_label":term["term_label"]})
    # Match both the sealed receipt and its display inventory. A changed or
    # replaced record is outside the replay. A retry leaves prior assignments
    # alone, including a term assigned by a newer review.
    return db.execute("""
        update private.personality_claims c
           set term_id=x.term_id,term_label=x.term_label,term_action=x.term_action
          from jsonb_to_recordset(%s) as x(claim_id text,receipt text,report_sha256 text,kind text,label text,
                                          evidence_ids text[],term_action text,term_id text,term_label text)
         where c.user_id=%s and c.term_id is null
           and (c.claim_id,c.receipt,c.kind,c.label,coalesce(c.memory_report_sha256,%s))=
               (x.claim_id,x.receipt,x.kind,x.label,x.report_sha256)
           and array(select unnest(c.evidence_ids) order by 1)=array(select unnest(x.evidence_ids) order by 1)
        """, (Jsonb(rows),owner,manifest["deck_digest"])).rowcount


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


def _apply_regroup(project, original, job, anchor, manifest):
    from datetime import datetime, timezone
    import personality_worker as worker
    from source_verification import _expiry

    objects = original/"objects"
    export = original/"export"
    marker = worker.ex.IMPORT
    with project.connection() as db:
        controls = project.control_files(db)
    expected = controls.get(marker)
    if not expected or not expected[0] or type(expected[1]) is not int or not 0 < expected[1] <= 65536:
        raise ValueError("Invalid current internal import object")
    # The Storage GET addresses a name, so pin its version before reading and
    # check it under a row lock afterward. Never overwrite a sealed input.
    with TemporaryDirectory() as temp:
        current = Path(temp)/marker
        project.download(current, marker)
        current_bytes = _bytes(current)
        if len(current_bytes) != expected[1]:
            raise ValueError("Current internal import size changed")
        with project.connection(write=True) as db:
            db.execute("""select source from public.source_connections where user_id=%s
                          order by source for update""", (project.owner,)).fetchall()
            live = project.files(db)
            view = worker.Live(project,db,live,objects)
            # Lock the physical rows, including the generation in the Storage keys.
            root = project.storage.root
            physical = set(view.local)
            if view.photo_cutoff:
                # The database snapshot, not Storage, owns this manifest.
                name = worker.source_files.MANIFEST
                if live[name] != anchor["files"].get(name) or _bytes(view.local[name]) != live.manifest:
                    raise ValueError("The frozen photo manifest changed")
                physical.remove(name)
            pinned = [f"{root}/{name}" for name in physical]
            locked = {name: [version,size] for name,version,size in db.execute("""
                select substr(name, length(%s) + 2),version,(metadata->>'size')::bigint
                  from storage.objects
                 where bucket_id='library-photos' and name=any(%s)
                   and private.import_storage_root(%s)=%s
                   and (name<>%s or owner_id=%s)
                 order by name for share
                """,(root,pinned,project.owner,root,f"{root}/{marker}",str(project.owner)))}
            if (locked.keys() != physical or locked.get(marker) != expected
                    or live.get(marker) != expected or marker not in anchor["files"]
                    or any(v != anchor["files"].get(name) for name,v in locked.items() if name != marker)
                    or any(live.get(name) != v for name,v in locked.items())):
                raise ValueError("A pinned source object changed during the regroup")
            archived = _bytes(view.local[marker])
            if (archived != _bytes(export/"consent.json") or
                    (expected == anchor["files"][marker] and archived != current_bytes)):
                raise ValueError("Archived internal import binding mismatch")
            view.local[marker] = current
            view.ready()
            worker.ex.run(view,owner_id=project.owner,recheck=export,memory_regroup=True)
            ends = _expiry(export)
            if ends is not None and ends <= datetime.now(timezone.utc):
                raise ValueError("The archived sources have expired")
            return backfill_terms(db,project.owner,job,manifest)


def main(argv=None):
    """Plan a metadata backfill from the two sealed publication folders."""
    import argparse
    import personality_worker as worker
    from replay_memory_terms import replay

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("original", type=Path, help="Original sealed job folder")
    parser.add_argument("refresh", type=Path, help="Appended Memories publication folder")
    parser.add_argument("--apply", action="store_true", help="Update exact matches in the bound worker project")
    args = parser.parse_args(argv)
    manifest = replay(args.original, args.refresh)
    planned = sum(len(t["claims"]) for t in manifest["terms"])
    print(f"{planned} of {manifest['claims_before']} archived claims have a verified term.")
    if not args.apply:
        return
    project = worker.Project(args.original.parent)
    job = json.loads(_bytes(project.root/"latest.json"))
    anchor = json.loads(_bytes(args.original/"anchor.json"))
    worker.check(job == anchor["job"] and job["import_id"] == manifest["import_id"],
                 "The archived job is no longer current")
    updated = _apply_regroup(project,args.original,job,anchor,manifest)
    print(f"Annotated {updated} matching claims.")


if __name__ == "__main__":
    main()
