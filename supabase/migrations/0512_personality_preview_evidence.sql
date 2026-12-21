-- A completed job for this reply may predate a new photo import. The scope
-- then returns the current full revision, a separate non-photo preview
-- revision and no current fingerprint. Match the same revision alternatives
-- as the phone read and swipe functions in 0507. A sealed result still wins.
-- Keep the 0511 policy and 0508 source/receipt checks on the preceding write.
begin;
set local lock_timeout = '3s';

create or replace function private.publish_personality_question_evidence(
    p_owner uuid,p_import_id uuid,p_items jsonb
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    candidate text;
    scope record;
begin
    if jsonb_typeof(p_items) is distinct from 'array' then return false; end if;
    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found then return false; end if;
    select q.revision into candidate from private.personality_questions q
     where q.user_id=p_owner and q.import_id=p_import_id and q.prediction_sha256 is null
       and q.answer is null and q.neutral_at is null limit 1;
    select * into scope from private.personality_question_scope(p_owner,p_import_id,candidate);
    if not found or exists (
        with submitted as (
            select item->>'receipt' as receipt, item->'evidence' as evidence
              from jsonb_array_elements(p_items) a(item)
        )
        select from private.personality_questions q
          left join submitted s on s.receipt=q.provenance->>'receipt'
          left join private.personality_question_evidence d
            on (d.user_id,d.import_id,d.question_id,d.receipt)=(q.user_id,q.import_id,q.question_id,s.receipt)
         where q.user_id=p_owner and q.import_id=p_import_id and q.provenance is not null
           and q.answer is null and q.neutral_at is null
           and ((q.revision is distinct from scope.input_revision
                 and (scope.fingerprint is not null or q.revision is distinct from scope.preview))
                or q.prediction_sha256 is distinct from scope.fingerprint
                or to_jsonb(private.personality_evidence_ids(s.evidence)) is distinct from q.provenance->'evidence_ids'
                or (d.receipt is not null and d.evidence<>s.evidence))
    ) or exists (select from jsonb_array_elements(p_items) a(item)
                 group by item->>'receipt' having count(distinct item->'evidence')>1)
    then return false; end if;

    insert into private.personality_question_evidence(user_id,import_id,question_id,receipt,evidence)
    select p_owner,p_import_id,q.question_id,item->>'receipt',item->'evidence'
      from private.personality_questions q
      join jsonb_array_elements(p_items) a(item) on item->>'receipt'=q.provenance->>'receipt'
     where q.user_id=p_owner and q.import_id=p_import_id and q.answer is null and q.neutral_at is null
    on conflict do nothing;
    delete from private.personality_question_evidence d
     where d.user_id=p_owner
       and not exists (select from private.personality_questions q
                        where (q.user_id,q.import_id,q.question_id,q.provenance->>'receipt')=
                              (d.user_id,d.import_id,d.question_id,d.receipt))
       and not exists (select from private.personality_response_history h
                        where (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')=
                              (d.user_id,d.import_id,d.question_id,d.receipt));
    return true;
end;
$$;
revoke all on function private.publish_personality_question_evidence(uuid,uuid,jsonb)
    from public, anon, authenticated;

commit;
