-- The worker reads one owner-scoped generation in the same snapshot as its
-- evidence. @feedback is reserved for delivery and is never a source grant.
begin;
set local lock_timeout = '3s';

create or replace function private.touch_personality_feedback()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
    if tg_table_name = 'personality_concept_aliases' and tg_op = 'INSERT' then
        -- Check the entire new batch together. A first spelling affects
        -- existing feedback only if it binds a legacy question or points
        -- to a concept that was already answered or deferred.
        insert into private.personality_source_generations(user_id,source)
        select distinct n.user_id,'@feedback' from new_aliases n
          join (
            select user_id,question_id,concept_key from private.personality_response_history
            union all
            select user_id,question_id,null from private.personality_question_deferrals
          ) f using (user_id)
          left join private.personality_concept_aliases a
            on (a.user_id,a.question_id)=(f.user_id,f.question_id)
         where n.question_id=f.question_id or n.concept_key=coalesce(a.concept_key,f.concept_key)
         order by n.user_id
        on conflict (user_id,source) do update set generation=excluded.generation;
        return null;
    end if;
    if tg_op = 'UPDATE' and old is not distinct from new then return null; end if;
    -- Include both owners if a correction moves a row. During account deletion
    -- the user is already absent and its generation cascades away.
    insert into private.personality_source_generations(user_id,source)
    select u.id,'@feedback' from public.users u
     where u.id in (old.user_id,new.user_id) order by u.id
    on conflict (user_id,source) do update set generation=excluded.generation;
    return null;
end;
$$;
revoke all on function private.touch_personality_feedback() from public, anon, authenticated;

create or replace trigger touch_personality_feedback
    after insert or update or delete on private.personality_response_history
    for each row execute function private.touch_personality_feedback();
create or replace trigger touch_personality_feedback
    after insert or update or delete on private.personality_claim_edits
    for each row execute function private.touch_personality_feedback();
create or replace trigger touch_personality_feedback
    after insert or update or delete on private.personality_question_deferrals
    for each row execute function private.touch_personality_feedback();
create or replace trigger touch_personality_feedback
    after update or delete on private.personality_concept_aliases
    for each row execute function private.touch_personality_feedback();
create or replace trigger bind_personality_feedback
    after insert on private.personality_concept_aliases
    referencing new table as new_aliases
    for each statement execute function private.touch_personality_feedback();
commit;
