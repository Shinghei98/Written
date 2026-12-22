-- Display metadata for a claim. The model receipt and user edits keep their identity.
begin;
set local lock_timeout = '3s';

alter table private.personality_claims
    add column if not exists memory_lists jsonb not null default '[]'::jsonb
        check (jsonb_typeof(memory_lists)='array'
               and not (memory_lists @? '$[*] ? (@.type() != "string" || @ like_regex "^\\s*$")')),
    add column if not exists evidence_score smallint check (evidence_score between 0 and 100);

-- Extend the existing authorized writer's INSERT, keeping its single publication
-- transaction, validation, and return behavior. Check the expected definition
-- so a different generation of the writer cannot silently lose the new fields.
do $upgrade$
declare
    def text := pg_get_functiondef(
        'private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[])'::regprocedure);
    before text := $old$(user_id,claim_id,ordinal,kind,label,reason,confidence,receipt,model,evidence_ids,evidence)
    select p_owner,c->>'id',ord,c->>'kind',c->>'label',c->>'reason',c->>'confidence',
           c->>'receipt',c->>'model',private.personality_evidence_ids(c->'evidence'),c->'evidence'$old$;
    after text := $new$(user_id,claim_id,ordinal,kind,label,reason,confidence,receipt,model,evidence_ids,evidence,memory_lists,evidence_score)
    select p_owner,c->>'id',ord,c->>'kind',c->>'label',c->>'reason',c->>'confidence',
           c->>'receipt',c->>'model',private.personality_evidence_ids(c->'evidence'),c->'evidence',
           coalesce(c->'memory_lists','[]'::jsonb),(c->>'evidence_score')::smallint$new$;
begin
    if strpos(def,before)>0 then execute replace(def,before,after);
    elsif strpos(def,after)=0 then raise exception 'Unexpected Memories publisher definition';
    end if;
end;
$upgrade$;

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
                'memory_lists',coalesce(c.memory_lists,'[]'::jsonb),'evidence_score',c.evidence_score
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
