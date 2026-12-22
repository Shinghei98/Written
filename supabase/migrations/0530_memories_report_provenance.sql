-- A Memories-only rerun uses the same authorized evidence and an independent model
-- response. The completed deck fingerprint continues to guard page availability;
-- evidence drill-downs and new edits bind to the claim's actual model report.
begin;
set local lock_timeout = '3s';

alter table private.personality_claims add column memory_report_sha256 text
    check (memory_report_sha256 ~ '^[a-f0-9]{64}$');

create or replace function private.personality_review_items(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_preview text
) returns table (claim_id text,kind text,label text,reason text,confidence text,
                 original_import_id uuid,revision text,prediction_sha256 text,receipt text,
                 model text,evidence_ids text[],answer text,correction text,hidden boolean,
                 edited boolean,evidence_count integer,ordinal bigint,token text,link_status text)
language sql stable security invoker set search_path = '' as $$
    select i.claim_id,i.kind,i.label,i.reason,
           case when left(i.claim_id,1)='K' and i.answer is null and i.correction is null
                then i.confidence else '' end,
           i.original_import_id,i.revision,coalesce(c.memory_report_sha256,i.prediction_sha256),i.receipt,i.model,i.evidence_ids,
           i.answer,i.correction,i.hidden,i.edited,i.evidence_count,i.ordinal,i.token,null::text
      from private.personality_review_items_0509(p_owner,p_import_id,p_revision,p_digest,p_preview) i
      left join private.personality_claims c
        on (c.user_id,c.claim_id,c.receipt)=(p_owner,i.claim_id,i.receipt)
     where left(i.claim_id,1)<>'K' or i.answer is not null or i.correction is not null
        or exists (select from private.personality_claim_reports r
                    where (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
                          (p_owner,p_import_id,p_revision,p_digest)
                      and r.selection_version=private.personality_card_selection())
$$;
revoke all on function private.personality_review_items(uuid,uuid,text,text,text)
    from public,anon,authenticated;

commit;
