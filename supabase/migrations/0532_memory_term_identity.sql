-- A reviewed subject is presentation metadata on the exact claim receipt.
-- Older rows can be annotated from the matching sealed report. A shared
-- display name or list is insufficient to establish an ontology identity.
begin;
set local lock_timeout = '3s';

alter table private.personality_claims
    add column if not exists term_id text check (term_id ~ '^[a-f0-9]{64}$'),
    add column if not exists term_label text check (
        (term_id is null) = (term_label is null) and
        (term_label is null or (term_label=btrim(term_label) and term_label ~ '[^[:space:]]'
                                and term_label !~ '[[:cntrl:]]'))),
    add column if not exists term_action text check (
        term_action is null or (term_id is not null and
            ((kind='interest' and term_action='') or
             (kind='experience' and term_action ~ '^[a-z]+(_[a-z]+)*$'))));

create or replace function private.publish_personality_claims(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_claims jsonb,p_excluded text[] default '{}'
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    if not private.current_personality_writer() then return false; end if;
    if jsonb_typeof(p_claims) is distinct from 'array' or p_excluded is null
       or exists(select from unnest(p_excluded) x where x is null or x !~ '[^[:space:]]')
    then return false; end if;
    if exists (
        select from jsonb_array_elements(p_claims) a(c)
         where jsonb_typeof(c) is distinct from 'object'
            or exists (select from unnest(array['id','kind','label','reason','confidence','model','receipt']) k
                        where jsonb_typeof(c->k) is distinct from 'string')
            or c->>'id' !~ '^K[0-9a-f]{32}$' or c->>'receipt' !~ '^[0-9a-f]{64}$'
            or c->>'kind' not in ('interest','experience','other')
            or c->>'label' !~ '[^[:space:]]' or c->>'model' !~ '[^[:space:]]'
            or exists (select from unnest(array['term_id','term_label','term_action']) k
                        where c ? k and jsonb_typeof(c->k) not in ('string','null'))
            or private.personality_evidence_ids(c->'evidence') is null
            or (cardinality(p_excluded)>0 and private.personality_evidence_ids(c->'evidence') && p_excluded)
    ) or (select count(*)<>count(distinct c->>'id') or count(*)<>count(distinct c->>'receipt')
            from jsonb_array_elements(p_claims) a(c))
    then return false; end if;

    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found or not exists (
        select from private.personality_question_scope(p_owner,p_import_id) s
         where s.input_revision=p_revision and s.fingerprint=p_digest
    ) then return false; end if;

    -- A source correction can invalidate a previously shown explanation.
    -- Retire the whole display, keeping the exact historical swipe and its
    -- original evidence references intact. Never show a misleading subset.
    if cardinality(p_excluded)>0 then
        if exists (
            select from private.personality_questions q
             where q.user_id=p_owner and q.import_id=p_import_id and q.answer is null and q.neutral_at is null
               and q.provenance->'evidence_ids' ?| p_excluded
        ) then return false; end if;
        delete from private.personality_question_evidence d using private.personality_response_history h
         where d.user_id=p_owner and (d.user_id,d.import_id,d.question_id,d.receipt)=
               (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')
           and h.provenance->'evidence_ids' ?| p_excluded;
    end if;

    delete from private.personality_claim_reports where user_id=p_owner;
    insert into private.personality_claim_reports(user_id,import_id,revision,prediction_sha256)
        values(p_owner,p_import_id,p_revision,p_digest);
    insert into private.personality_claims
        (user_id,claim_id,ordinal,kind,label,reason,confidence,receipt,model,evidence_ids,evidence,
         memory_lists,evidence_score,term_id,term_label,term_action)
    select p_owner,c->>'id',ord,c->>'kind',c->>'label',c->>'reason',c->>'confidence',
           c->>'receipt',c->>'model',private.personality_evidence_ids(c->'evidence'),c->'evidence',
           coalesce(c->'memory_lists','[]'::jsonb),(c->>'evidence_score')::smallint,
           c->>'term_id',c->>'term_label',c->>'term_action'
      from jsonb_array_elements(p_claims) with ordinality a(c,ord);
    return true;
end;
$$;

create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
        'items',coalesce((
            select jsonb_agg(jsonb_build_object(
                'id',i.claim_id,'kind',i.kind,'label',i.label,'reason',i.reason,'confidence',i.confidence,
                'receipt',i.token,'answer',i.answer,'correction',i.correction,'hidden',i.hidden,
                'added',left(i.claim_id,1)='U','question',left(i.claim_id,1)='Q',
                'edited',i.edited,'evidence_count',i.evidence_count,'link_status',i.link_status,
                'memory_lists',coalesce(c.memory_lists,'[]'::jsonb),'evidence_score',c.evidence_score,
                'term_id',c.term_id,'term_label',c.term_label,'term_action',c.term_action
            ) order by i.ordinal,i.claim_id)
              from private.personality_review_items(auth.uid(),p_import_id,s.input_revision,s.fingerprint,s.preview) i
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

commit;
