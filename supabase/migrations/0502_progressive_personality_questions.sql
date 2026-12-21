-- A verified question can arrive before the quiet period and before a job
-- exists. Only the final receipt establishes completion of the whole import.
begin;
set local lock_timeout = '3s';

-- Keep a response attached to the exact question the owner saw. Its old
-- ordinal may be reused in a later batch. Disconnection still erases it.
alter table private.personality_questions
    drop constraint personality_questions_user_id_fkey,
    drop constraint personality_questions_user_id_ordinal_key,
    add column source text not null default 'chatgpt' check (source = 'chatgpt'),
    add foreign key (user_id, source) references public.source_connections(user_id, source)
        on delete cascade,
    alter column prediction_sha256 drop not null;
create index personality_questions_pending on private.personality_questions(user_id, ordinal)
    where answer is null;

-- The Realtime event is a wakeup only. An unfiltered DELETE carries just a
-- random primary key. Question text, evidence, answers and hashes stay private.
create table public.personality_question_signals (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null unique,
    source text not null default 'chatgpt' check (source = 'chatgpt'),
    import_id uuid not null,
    changed_at timestamptz not null default clock_timestamp(),
    foreign key (user_id, source) references public.source_connections(user_id, source)
        on delete cascade
);
alter table public.personality_question_signals enable row level security;
revoke all on public.personality_question_signals from public, anon, authenticated;
grant select on public.personality_question_signals to authenticated;
create policy own_personality_question_signal on public.personality_question_signals
    for select to authenticated using (user_id = (select auth.uid()));
do $$
begin
    if exists (select from pg_catalog.pg_publication
                where pubname = 'supabase_realtime' and not puballtables)
       and not exists (select from pg_catalog.pg_publication_tables
                        where pubname = 'supabase_realtime' and schemaname = 'public'
                          and tablename = 'personality_question_signals') then
        alter publication supabase_realtime add table public.personality_question_signals;
    end if;
end;
$$;

-- A late queue request can supersede an older job after the new questions
-- have already arrived. Preserve these and past answers to this same import.
create or replace function private.clear_personality_questions() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    delete from private.personality_questions
     where user_id = new.user_id and (import_id <> new.import_id
          or (answer is null and revision <> new.revision));
    if found then
        update public.personality_question_signals
           set import_id = new.import_id, changed_at = clock_timestamp()
         where user_id = new.user_id;
    end if;
    return new;
end;
$$;

-- The current active reply, import marker and exact evidence snapshot are
-- required on every read, answer and write. A NULL fingerprint means the
-- snapshot is still open. A broken completion receipt never reopens it.
create function private.personality_question_scope(p_owner uuid, p_import_id uuid)
returns table (input_revision text, fingerprint text)
language sql stable strict security invoker set search_path = '' as $$
    with snapshot as materialized (
        select private.personality_revision(p_owner) as rev
         where private.profile_test_eligible(p_owner)
           and exists (select from storage.objects where bucket_id = 'library-photos'
                        and name = p_owner::text || '/internal-import.json')
           and exists (
               select from public.summary_distilled_records d
                 join public.source_connections c using (user_id, source)
                where d.user_id = p_owner and d.source = 'chatgpt'
                  and d.data_type = 'personality_v4' and d.item_id = 'current'
                  and d.removed_at is null and d.extra->>'import_id' = p_import_id::text
                  and p_import_id <> '00000000-0000-0000-0000-000000000000'
                  and coalesce(d.extra->>'provider', 'chatgpt') in ('chatgpt', 'claude', 'gemini')
                  and coalesce(d.extra->>'lifecycle_state', 'active') = 'active'
                  and not exists (select from jsonb_each_text(d.extra) as f(k,v)
                      where f.k in ('synthetic','is_synthetic','excluded','is_excluded','removed','revoked',
                                    'deleted','removed_at','removed_by_user','revoked_at','excluded_at','deleted_at')
                        and lower(trim(f.v)) not in ('0','','false','none'))
           )
    )
    select s.rev, d.extra->>'prediction_sha256'
      from snapshot s
      left join private.personality_jobs j on j.user_id = p_owner and j.import_id = p_import_id
           and j.revision = s.rev and j.completed_at is not null
      left join public.summary_distilled_records d on d.user_id = j.user_id and d.source = j.source
           and d.data_type = 'personality_result' and d.item_id = 'current' and d.removed_at is null
           and d.extra->>'import_id' = p_import_id::text
     where j.user_id is null or d.extra->>'prediction_sha256' ~ '^[0-9a-f]{64}$'
$$;
revoke all on function private.personality_question_scope(uuid,uuid) from public, anon, authenticated;

-- Worker-only full replacement of the pending list. A retry, reordering or
-- final ranking cannot restore an answered question. Bind the tap token to
-- the revision and wording so an obsolete card cannot answer a changed one.
create function private.replace_personality_questions(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_digest text
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    if jsonb_typeof(p_cards) is distinct from 'array' then return false; end if;
    if exists (
        select from jsonb_array_elements(p_cards) as a(item)
         where jsonb_typeof(item->'id') is distinct from 'string'
            or item->>'id' !~ '^Q[0-9a-f]{24}$'
            or jsonb_typeof(item->'question') is distinct from 'string'
            or length(item->>'question') not between 1 and 160
            or right(item->>'question',1) <> '?'
    ) then return false; end if;

    -- Serialize with an incoming answer, reconnect and the final receipt.
    perform from public.source_connections
     where user_id = p_owner and source = 'chatgpt' for update;
    if not found or not exists (
        select from private.personality_question_scope(p_owner,p_import_id) s
         where s.input_revision = p_revision and s.fingerprint is not distinct from p_digest
    ) then return false; end if;

    delete from private.personality_questions q
     where q.user_id = p_owner and (q.import_id <> p_import_id or
           (q.answer is null and not exists (select from jsonb_array_elements(p_cards) as a(item)
                                             where item->>'id' = q.question_id)));
    with incoming as (
        select distinct on (item->>'id') item->>'id' as id, item->>'question' as wording, ord
          from jsonb_array_elements(p_cards) with ordinality as a(item,ord)
         order by item->>'id', ord
    )
    insert into private.personality_questions as q
        (user_id, import_id, revision, prediction_sha256, question_id, card_id, ordinal, question)
    select p_owner, p_import_id, p_revision, p_digest, id,
           'Q' || left(encode(sha256(convert_to(jsonb_build_array(
               p_owner, p_import_id, p_revision, id, wording)::text,'UTF8')), 'hex'),24),
           ord::integer, wording
      from incoming
    on conflict (user_id, question_id) do update
       set revision = excluded.revision, prediction_sha256 = excluded.prediction_sha256,
           card_id = excluded.card_id, ordinal = excluded.ordinal, question = excluded.question
     where q.answer is null and (q.card_id, q.prediction_sha256, q.ordinal)
           is distinct from (excluded.card_id, excluded.prediction_sha256, excluded.ordinal);

    insert into public.personality_question_signals(user_id,import_id)
    values (p_owner,p_import_id)
    on conflict (user_id) do update
       set import_id = excluded.import_id, changed_at = clock_timestamp();
    return true;
end;
$$;
revoke all on function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
    from public, anon, authenticated;

create or replace function api.personality_questions(p_import_id uuid)
returns table (id text, question text, "position" integer)
language sql stable security definer set search_path = '' as $$
    select q.card_id, q.question, q.ordinal
      from private.personality_question_scope(auth.uid(),p_import_id) s
      join private.personality_questions q on q.revision = s.input_revision
           and q.prediction_sha256 is not distinct from s.fingerprint
     where q.user_id = (select auth.uid()) and q.import_id = p_import_id and q.answer is null
     order by q.ordinal
$$;

create or replace function api.answer_personality_question(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    current_rev text;
    digest text;
begin
    if owner_id is null or p_answer is null or p_question_id is null then return false; end if;
    perform from public.source_connections
     where user_id = owner_id and source = 'chatgpt' for update;
    if not found then return false; end if;
    select s.input_revision, s.fingerprint into current_rev, digest
      from private.personality_question_scope(owner_id,p_import_id) s;
    if not found then return false; end if;
    update private.personality_questions q set answer = p_answer, answered_at = clock_timestamp()
     where q.user_id = owner_id and q.import_id = p_import_id and q.card_id = p_question_id
       and q.revision = current_rev and q.prediction_sha256 is not distinct from digest
       and q.answer is null;
    if not found then
        -- Retry after a lost acknowledgment, including across finalization.
        return exists (select from private.personality_questions q
                        where q.user_id = owner_id and q.import_id = p_import_id
                          and q.revision = current_rev and q.card_id = p_question_id
                          and q.answer = p_answer);
    end if;
    update public.personality_question_signals set changed_at = clock_timestamp()
     where user_id = owner_id and import_id = p_import_id;
    return true;
end;
$$;
notify pgrst, 'reload schema';
commit;
