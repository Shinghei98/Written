-- The private report header is replaced on every publication, including a
-- correction with the same digest. A missing agreement leaves the city null.
-- The stamp is a presentation choice and never creates a claim or a swipe.
begin;
set local lock_timeout = '3s';

alter table private.personality_claim_reports
    add column if not exists origin_city text check (
        origin_city is null or (
            char_length(origin_city) between 1 and 64
            and origin_city !~ U&'[[:cntrl:]\007F-\009F\2028\2029]'
            and origin_city = btrim(origin_city,
                U&' \00A0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\202F\205F\3000')
        ));

-- Keep 0536's owner, revision, receipt and selection checks on the same row.
create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    with confirmations as materialized (
        select * from private.personality_confirmed_swipes(auth.uid())
    )
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
        'originCity',r.origin_city,
        'items',coalesce((
            select jsonb_agg(jsonb_build_object(
                'id',i.claim_id,'kind',i.kind,'label',i.label,'reason',i.reason,'confidence',i.confidence,
                'receipt',i.token,'answer',coalesce(i.answer,case when f.question_id is not null then 'yes' end),
                'favourite',coalesce(f.favourite,false),'correction',i.correction,'hidden',i.hidden,
                'added',left(i.claim_id,1)='U','question',left(i.claim_id,1)='Q',
                'edited',i.edited,'evidence_count',i.evidence_count,'link_status',i.link_status,
                'memory_lists',coalesce(c.memory_lists,'[]'::jsonb),'evidence_score',c.evidence_score,
                'term_id',c.term_id,'term_label',c.term_label,'term_action',c.term_action
            ) order by i.ordinal,i.claim_id)
              from private.personality_review_items(auth.uid(),p_import_id,s.input_revision,s.fingerprint,s.preview) i
              left join confirmations f
                on (i.claim_id=f.question_id and i.original_import_id=f.import_id and i.receipt=f.receipt
                    or i.claim_id=f.claim_id and i.answer is null and i.correction is null and not i.edited)
               and not i.hidden
              left join private.personality_claims c
                on (c.user_id,c.claim_id,c.receipt)=(r.user_id,i.claim_id,i.receipt)
               and (i.original_import_id,i.revision,i.prediction_sha256)=
                   (r.import_id,r.revision,coalesce(c.memory_report_sha256,r.prediction_sha256))
               and i.correction is null
        ),'[]'::jsonb))
      from private.personality_review_scope(auth.uid(),p_import_id) s
      left join private.personality_claim_reports r
        on (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
           (auth.uid(),p_import_id,s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection()
$$;
revoke all on function api.personality_claim_review(uuid) from public,anon;
grant execute on function api.personality_claim_review(uuid) to authenticated;

notify pgrst, 'reload schema';
commit;
