-- A model suggestion stays tentative until its owner answers that claim.
-- Read the original claims and explicit edits directly, including for older
-- decks whose receipts carry group or parent links. No historical row changes.
begin;
set local lock_timeout = '3s';

create or replace function private.personality_review_items(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_preview text
) returns table (claim_id text,kind text,label text,reason text,confidence text,
                 original_import_id uuid,revision text,prediction_sha256 text,receipt text,
                 model text,evidence_ids text[],answer text,correction text,hidden boolean,
                 edited boolean,evidence_count integer,ordinal bigint,token text,link_status text)
language sql stable security invoker set search_path = '' as $$
    select i.claim_id,i.kind,i.label,i.reason,
           case when left(i.claim_id,1)='K' and i.answer is null and i.correction is null
                then 'tentative' else '' end,
           i.original_import_id,i.revision,i.prediction_sha256,i.receipt,i.model,i.evidence_ids,
           i.answer,i.correction,i.hidden,i.edited,i.evidence_count,i.ordinal,i.token,null::text
      from private.personality_review_items_0509(p_owner,p_import_id,p_revision,p_digest,p_preview) i
$$;
revoke all on function private.personality_review_items(uuid,uuid,text,text,text)
    from public,anon,authenticated;
commit;
