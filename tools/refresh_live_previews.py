"""Read-only record inspection. No deck generation or publication."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import internal_testers as pilot
from personality_worker import check
from prepare_internal_recall import _bytes
import swipe_receipts as receipts


def implementation():
    check(receipts.IMPLEMENTATION == receipts._implementation(), "Worker changed during review")
    return receipts.digest([receipts.IMPLEMENTATION, sha256(_bytes(Path(__file__))).hexdigest()])


def roster(base, db):
    rows = pilot.discover(base, db)
    check(len(rows) == 2 and base.owner in rows, "Expected only owner and one tester")
    return {owner: rows[owner][0] for owner in sorted(rows, key=lambda x: x != base.owner)}


def audit(db, owner):
    """Hash each complete row in Postgres. Only opaque fingerprints leave it."""
    tables = {"answered": "questions", "history": "response_history",
              "edits": "claim_edits", "deferrals": "question_deferrals"}
    parts = []
    for label, table in tables.items():
        clause = " and (q.answer is not null or q.neutral_at is not null)" if label == "answered" else ""
        parts.append(f"""select '{label}',encode(sha256(convert_to(to_jsonb(q)::text,'UTF8')),'hex')
                         from private.personality_{table} q where q.user_id=%s{clause}""")
    out = {name: [] for name in tables}
    for name, digest in db.execute(" union all ".join(parts), (owner,)*len(parts)).fetchall():
        out[name].append(digest)
    return {name: sorted(rows) for name, rows in out.items()}


def preserved(before, after):
    check(before.keys() == after.keys() and all(set(v) <= set(after[k]) for k, v in before.items()),
          "Original answers, history, edits or deferrals changed")


def read_deck(db, project):
    """Retain immutable card identity separately so a concurrent swipe is safe."""
    project.confirm(db)
    rows = db.execute("""
        select import_id::text,revision,question_id,question,card_id,ordinal,
               skip_if_yes,provenance,prediction_sha256,
               answer is not null or neutral_at is not null
          from private.personality_questions where user_id=%s order by ordinal,question_id
    """, (project.owner,)).fetchall()
    return [dict(batch=batch, revision=rev, id=qid, question=text, token=token, position=pos,
                 skip_if_yes=list(parents), proof=proof, sealed=digest, answered=done)
            for batch, rev, qid, text, token, pos, parents, proof, digest, done in rows]
