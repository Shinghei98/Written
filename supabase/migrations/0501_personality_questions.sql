-- Serve only the current owner's sealed, factual questions. No evidence,
-- drafts or answers are added to the public profile or to source data.
begin;
set local lock_timeout = '3s';

create table private.personality_questions (
    user_id uuid not null references private.personality_jobs(user_id) on delete cascade,
    import_id uuid not null,
    revision text not null check (revision ~ '^[0-9a-f]{64}$'),
    prediction_sha256 text not null check (prediction_sha256 ~ '^[0-9a-f]{64}$'),
    question_id text not null check (question_id ~ '^Q[0-9a-f]{24}$'),
    card_id text not null check (card_id ~ '^Q[0-9a-f]{24}$'),
    ordinal integer not null check (ordinal > 0),
    question text not null check (length(question) between 1 and 160 and right(question,1) = '?'),
    answer boolean,
    answered_at timestamptz,
    check ((answer is null) = (answered_at is null)),
    primary key (user_id, card_id),
    unique (user_id, ordinal),
    unique (user_id, question_id)
);
alter table private.personality_questions enable row level security;
revoke all on private.personality_questions from public, anon, authenticated;

create function private.clear_personality_questions() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    delete from private.personality_questions where user_id = old.user_id;
    return new;
end;
$$;
revoke all on function private.clear_personality_questions() from public, anon, authenticated;
create trigger clear_personality_questions after update of revision, import_id
    on private.personality_jobs for each row
    when ((old.revision, old.import_id) is distinct from (new.revision, new.import_id))
    execute function private.clear_personality_questions();

-- Check freshness once per request, even with hundreds of cards.
create function private.current_personality_result(p_owner uuid, p_import_id uuid)
returns text language sql stable strict security invoker set search_path = '' as $$
    select d.extra->>'prediction_sha256'
      from private.personality_jobs j
      join public.summary_distilled_records d on d.user_id = j.user_id and d.source = j.source
     where j.user_id = p_owner and j.import_id = p_import_id and j.completed_at is not null
       and d.data_type = 'personality_result' and d.item_id = 'current' and d.removed_at is null
       and d.extra->>'import_id' = j.import_id::text
       and private.profile_test_eligible(p_owner)
       and exists (select from storage.objects where bucket_id = 'library-photos'
                    and name = p_owner::text || '/internal-import.json')
       and j.revision = private.personality_revision(p_owner)
$$;
revoke all on function private.current_personality_result(uuid,uuid) from public, anon, authenticated;

create function api.personality_questions(p_import_id uuid)
returns table (id text, question text, "position" integer)
language sql stable security definer set search_path = '' as $$
    select q.card_id, q.question, q.ordinal
      from private.personality_questions q
      join private.personality_jobs j using (user_id, import_id, revision)
     where q.user_id = (select auth.uid()) and q.import_id = p_import_id and q.answer is null
       and q.prediction_sha256 = (select private.current_personality_result(auth.uid(),p_import_id))
     order by q.ordinal
$$;
revoke all on function api.personality_questions(uuid) from public, anon;
grant execute on function api.personality_questions(uuid) to authenticated;

create function api.answer_personality_question(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    fingerprint text;
begin
    if owner_id is null or p_answer is null or p_question_id is null then return false; end if;
    perform from private.personality_jobs
     where user_id = owner_id and import_id = p_import_id and completed_at is not null for update;
    if not found then return false; end if;
    fingerprint := private.current_personality_result(owner_id, p_import_id);
    if fingerprint is null then return false; end if;
    -- A repeated tap or retried response is safe. Never change a prior answer.
    update private.personality_questions q
       set answer = p_answer, answered_at = coalesce(q.answered_at,clock_timestamp())
      from private.personality_jobs j
     where q.user_id = owner_id and q.import_id = p_import_id and q.card_id = p_question_id
       and q.prediction_sha256 = fingerprint and (q.answer is null or q.answer = p_answer)
       and j.user_id = q.user_id and j.import_id = q.import_id and j.revision = q.revision;
    return found;
end;
$$;
revoke all on function api.answer_personality_question(uuid,text,boolean) from public, anon;
grant execute on function api.answer_personality_question(uuid,text,boolean) to authenticated;

notify pgrst, 'reload schema';
commit;
