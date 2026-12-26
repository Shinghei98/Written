"""Seal a finished internal Sol run, then publish only its current Personality completion receipt."""
from hashlib import sha256
import hmac
import json
from uuid import UUID

from prepare_internal_recall import SUPPORTED, _active, _bytes, _personality_provider
from written_ontology import sol_recall
from written_ontology.sol_pipeline import _json


def _publish(conn, owner, proof, digest):
    sol_recall.require_direct_proof(proof)
    # append_source_records updates the connection in the same transaction as its new
    # summary. Lock before looking up the latest import so a reconnect cannot race us.
    conn.execute("set local time zone 'UTC'")
    links = conn.execute("""
        select c.source, case when c.source='photos' and exists (
            select from private.personality_photo_cutoffs p
             where p.user_id=c.user_id and p.import_id=%s::uuid
          ) then to_jsonb(c)->>'connected_at' else to_jsonb(c)->>'last_distilled_at' end
        from public.source_connections c
        where c.user_id = %s and c.source = any(%s)
        order by c.source for update of c
    """, (proof["chatgpt_import_id"], owner, sorted(SUPPORTED))).fetchall()
    if sha256(_json(sorted(links)).encode()).hexdigest() != proof["connection_digest"]:
        raise ValueError("Connections changed after preparation")
    # A superseded build 75 preset is bound into the signed proof. A later
    # decision (including withdrawal) or its disappearance invalidates the run.
    current = conn.execute("""
        select d.extra, encode(sha256(convert_to(d.detail,'UTF8')), 'hex')
        from public.summary_distilled_records d
        where d.user_id = %s and d.source = 'chatgpt' and d.data_type = 'personality_v4'
          and d.item_id = 'current' and d.removed_at is null
          and private.profile_test_eligible(d.user_id)
          and exists (select from private.current_import_objects where bucket_id = 'library-photos'
                      and name = d.user_id::text || '/internal-import.json')
          and (select coalesce(version, '') from private.current_import_objects where bucket_id = 'library-photos'
               and name = d.user_id::text || '/recall-consent.json') is not distinct from %s::text
    """, (owner, proof.get("superseded_preset_version"))).fetchone()
    import_id = proof["chatgpt_import_id"]
    provider = proof.get("personality_provider", "chatgpt")
    if (not current or current[0].get("import_id") != import_id or not _active(current[0])
            or _personality_provider(current[0]) != provider
            or current[1] != proof["chatgpt_detail_sha256"]):
        raise ValueError("Personality import unavailable or superseded")
    # This is a result marker, not a new distillation. Preserve last_distilled_at.
    conn.execute("""
        insert into public.distilled_records
          (user_id, source, data_type, item_id, name, creator, detail, extra, collected_at, distilled_at)
        values (%s, 'chatgpt', 'personality_result', 'current', 'Analysis complete', '', '',
                jsonb_build_object('import_id', %s::text, 'prediction_sha256', %s::text,
                                   'provider', %s::text), now(), now())
    """, (owner, import_id, digest, provider))


def verified_proof(run, owner_id, key):
    """Check the operator's signed source and reader version before using a saved run."""
    owner = UUID(str(owner_id))
    proof = json.loads(_bytes(run/"proof.json"))
    sol_recall.require_direct_proof(proof)
    unsigned = proof.copy()
    binding = unsigned.pop("chatgpt_binding", "")
    secret = _bytes(key)
    if len(secret) < 16:
        raise ValueError("Invalid owner binding")
    scoped = hmac.digest(secret, owner.bytes, "sha256")
    expected = hmac.new(scoped, _json(unsigned).encode(), sha256).hexdigest()
    if (not owner.int or not isinstance(binding, str) or not hmac.compare_digest(binding, expected)
            or not proof["cards_by_source"].get(proof.get("personality_provider", "chatgpt"))):
        raise ValueError("Missing or mismatched Personality run")
    return proof


def verified_receipt(*, run, output, owner_id, key):
    """No network access until the run passes owner, source, review and citation checks."""
    owner = UUID(str(owner_id))
    proof = verified_proof(run, owner, key)
    sol_recall.seal(run, output)
    freeze = json.loads(_bytes(output/"freeze.json"))
    raw = _bytes(output/"predictions.json")
    report = json.loads(raw)
    sol_recall.require_direct_report(report)
    digest = sha256(raw).hexdigest()
    if (freeze["inputs"] != proof or not freeze["evidence_count"]
            or freeze["claim_count"] != len(report["claims"]) or freeze["evidence_count"] != len(report["evidence"])
            or freeze["prediction_sha256"] != digest):
        raise ValueError("Missing or mismatched sealed predictions")
    return owner, proof, digest
