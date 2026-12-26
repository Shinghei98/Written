-- Favourite confirms the claim and records that the person strongly agrees.
-- Existing truth labels, historical receipts and older clients keep their meaning.
begin;
set local lock_timeout = '3s';

alter table private.personality_questions add column if not exists favourite boolean
    not null default false check (not favourite or answer is true);
alter table private.personality_response_history add column if not exists favourite boolean
    not null default false check (not favourite or response = 'yes');

create or replace function private.remember_personality_response() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    insert into private.personality_response_history
        (user_id,import_id,question_id,question,concept_key,response,answered_at,provenance,favourite)
    values (new.user_id,new.import_id,new.question_id,new.question,
            coalesce((select a.concept_key from private.personality_concept_aliases a
                       where a.user_id = new.user_id and a.question_id = new.question_id),new.concept_key),
            case when new.neutral_at is not null then 'neutral' when new.answer then 'yes' else 'no' end,
            coalesce(new.answered_at,new.neutral_at),new.provenance,new.favourite);
    return new;
end;
$$;

create or replace function private.record_personality_response(
    p_import_id uuid, p_question_id text, p_answer boolean, p_favourite boolean
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
begin
    if owner_id is null or p_question_id is null or p_favourite is null
        or (p_favourite and p_answer is not true) then return false; end if;
    perform from public.source_connections where user_id=owner_id and source='chatgpt' for update;
    if not found then return false; end if;
    update private.personality_questions q
       set answer=p_answer, favourite=p_favourite,
           answered_at=case when p_answer is not null then clock_timestamp() end,
           neutral_at=case when p_answer is null then clock_timestamp() end
     where q.user_id=owner_id and q.import_id=p_import_id and q.card_id=p_question_id
       and q.answer is null and q.neutral_at is null
       and exists (select from private.personality_policy_cards(owner_id,p_import_id) v
                    where v.show_card and v.card_id=p_question_id);
    if found then return true; end if;
    -- Only an exact retry for the same sealed result is acknowledged.
    return exists (
        select from private.personality_questions q
          join private.personality_question_scope(owner_id,p_import_id) s
            on (s.input_revision,s.fingerprint)=(q.revision,q.prediction_sha256)
         where q.user_id=owner_id and q.import_id=p_import_id and q.card_id=p_question_id
           and q.favourite=p_favourite
           and (q.answer=p_answer or (p_answer is null and q.neutral_at is not null))
    );
end;
$$;
revoke all on function private.record_personality_response(uuid,text,boolean,boolean) from public,anon,authenticated;

-- Keep the existing True, False and neutral RPCs on the same write path.
create or replace function private.record_personality_response(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language sql volatile security invoker set search_path = '' as $$
    select private.record_personality_response(p_import_id,p_question_id,p_answer,false)
$$;

create or replace function api.favourite_personality_question(p_import_id uuid, p_question_id text)
returns boolean language sql volatile security definer set search_path = '' as $$
    select private.record_personality_response(p_import_id,p_question_id,true,true)
$$;
revoke all on function api.favourite_personality_question(uuid,text) from public,anon;
grant execute on function api.favourite_personality_question(uuid,text) to authenticated;

notify pgrst,'reload schema';
commit;
