-- Preserve the original yes/no answer and receipt. A Favourite is one explicit
-- confirmation of this proposition, scoped to the person who made the swipe.
begin;
set local lock_timeout = '3s';

create function private.personality_effective_responses_with_strength(p_owner uuid)
returns table (user_id uuid,import_id uuid,question_id text,question text,concept_key text,response text,
               answered_at timestamptz,origin text,provenance jsonb,original_response text,
               original_answered_at timestamptz,edited boolean,correction text,hidden boolean,recency bigint,
               favourite boolean,claim_id text)
language sql stable security invoker set search_path = '' as $$
    with keyed as (
        select h.*, raw.favourite as original_favourite,
               -- The publisher uses this key only for a directly matched proposition.
               case when h.provenance#>>'{ontology,proposition}' ~ '^[0-9a-f]{64}$'
                    then 'K'||left(h.provenance#>>'{ontology,proposition}',32) end as claim_id
          from private.personality_effective_responses(p_owner) h
          join private.personality_response_history raw using (user_id,import_id,question_id)
    ), reviewed as (
        select h.*,
               h.hidden or coalesce(v.hidden,false) or coalesce(e.operation='correct'
                   or (e.operation in ('no','neutral') and e.edited_at>=h.answered_at),false) as withheld,
               coalesce(e.operation='yes' and e.edited_at>=h.answered_at,false) as reconfirmed
          from keyed h
          left join private.personality_latest_claim_edits(p_owner) e on e.claim_id=h.claim_id
          left join private.personality_claim_visibility(p_owner) v on v.claim_key=h.claim_id
    )
    select user_id,import_id,question_id,question,concept_key,response,answered_at,origin,provenance,
           original_response,original_answered_at,edited,correction,withheld,recency,
           original_favourite and response='yes' and not edited and not withheld and not reconfirmed and recency=1,claim_id
      from reviewed
$$;
revoke all on function private.personality_effective_responses_with_strength(uuid) from public,anon,authenticated;

-- Resolve the latest answer before selecting positive examples. An ambiguous tie,
-- a hidden claim or a wording correction cannot supply an endorsement.
create function private.personality_confirmed_swipes(p_owner uuid)
returns table (import_id uuid,question_id text,question text,receipt text,claim_id text,favourite boolean)
language sql stable security invoker set search_path = '' as $$
    with current_responses as (
        select h.*, coalesce(h.claim_id,h.concept_key,h.question_id) as exact_key,
               count(*) over (partition by coalesce(h.concept_key,h.question_id)) as alias_ties
          from private.personality_effective_responses_with_strength(p_owner) h where h.recency=1
    ), resolved as (
        select h.*, rank() over (partition by exact_key order by answered_at desc nulls last) as priority,
               count(*) over (partition by exact_key,answered_at) as ties
          from current_responses h
    )
    select h.import_id,h.question_id,h.question,h.provenance->>'receipt',h.claim_id,h.favourite
      from resolved h
     where h.priority=1 and h.ties=1 and h.alias_ties=1 and not h.hidden and h.response='yes'
       and h.origin='live' and h.original_answered_at is not null and h.question is not null
       and h.provenance->>'receipt' is not null
$$;
revoke all on function private.personality_confirmed_swipes(uuid) from public,anon,authenticated;

create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    with confirmations as materialized (
        select * from private.personality_confirmed_swipes(auth.uid())
    )
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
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
