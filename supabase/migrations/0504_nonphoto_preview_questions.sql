-- An in-flight photo upload can change the final revision thousands of
-- times. Verified questions derived exclusively from other connected
-- sources can remain answerable during that upload. Registration of a new
-- import and withdrawal still supersede old cards.
begin;
set local lock_timeout = '3s';

create or replace function private.clear_personality_questions() returns trigger
language plpgsql security invoker set search_path = '' as $$
declare
    preview text := private.personality_preview_revision(new.user_id);
begin
    delete from private.personality_questions
     where user_id = new.user_id and (import_id <> new.import_id
          or (answer is null and revision not in (new.revision, preview)));
    if found then
        update public.personality_question_signals
           set import_id = new.import_id, changed_at = clock_timestamp()
         where user_id = new.user_id;
    end if;
    return new;
end;
$$;

create or replace function private.replace_personality_questions(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_digest text
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    snapshot text;
    receipt text;
    preview text;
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
    if not found or p_revision is null then return false; end if;
    select s.input_revision, s.fingerprint into snapshot, receipt
      from private.personality_question_scope(p_owner,p_import_id) s;
    if not found or receipt is distinct from p_digest then return false; end if;
    preview := private.personality_preview_revision(p_owner);

    if p_revision = preview then
        -- The worker checks each contributing evidence partition before this
        -- call. Require an explicit list of connected non-photo dependencies
        -- for every preview card. A sealed result always needs the full hash.
        if p_digest is not null or exists (
            select from jsonb_array_elements(p_cards) as a(item)
             where jsonb_typeof(item->'sources') is distinct from 'array'
                or item->'sources' = '[]'::jsonb
        ) then return false; end if;
        if exists (
            select from jsonb_array_elements(p_cards) as a(item)
             where exists (
                 select from jsonb_array_elements_text(item->'sources') as dep(source)
                  where not exists (select from public.source_connections c
                                     where c.user_id = p_owner and c.source = dep.source
                                       and c.source not in ('photos','user'))
             ) or exists (
                 select from jsonb_array_elements_text(item->'sources') as dep(source)
                  group by dep.source having count(*) > 1
             )
        ) then return false; end if;
    elsif p_revision <> snapshot then
        return false;
    end if;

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
           -- Preserve a pending tap across an unchanged preview-to-full handoff.
           card_id = case when q.revision in (preview, excluded.revision)
                            and q.question = excluded.question then q.card_id else excluded.card_id end,
           ordinal = excluded.ordinal, question = excluded.question
     where q.answer is null and (q.revision, q.question, q.prediction_sha256, q.ordinal)
           is distinct from (excluded.revision, excluded.question, excluded.prediction_sha256, excluded.ordinal);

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
    with scope as materialized (
        select s.*, case when s.fingerprint is null then private.personality_preview_revision(auth.uid()) end preview
          from private.personality_question_scope(auth.uid(),p_import_id) s
    )
    select q.card_id, q.question, q.ordinal
      from scope s
      join private.personality_questions q on q.revision in (s.input_revision, s.preview)
           and q.prediction_sha256 is not distinct from s.fingerprint
     where q.user_id = (select auth.uid()) and q.import_id = p_import_id and q.answer is null
     order by q.ordinal
$$;

create or replace function api.answer_personality_question(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    current_rev text;
    preview text;
    digest text;
begin
    if owner_id is null or p_answer is null or p_question_id is null then return false; end if;
    perform from public.source_connections
     where user_id = owner_id and source = 'chatgpt' for update;
    if not found then return false; end if;
    select s.input_revision, s.fingerprint into current_rev, digest
      from private.personality_question_scope(owner_id,p_import_id) s;
    if not found then return false; end if;
    preview := private.personality_preview_revision(owner_id);
    update private.personality_questions q set answer = p_answer, answered_at = clock_timestamp()
     where q.user_id = owner_id and q.import_id = p_import_id and q.card_id = p_question_id
       and (q.revision = current_rev or (digest is null and q.revision = preview))
       and q.prediction_sha256 is not distinct from digest
       and q.answer is null;
    if not found then
        -- Retry after a lost acknowledgment, including across finalization.
        return exists (select from private.personality_questions q
                        where q.user_id = owner_id and q.import_id = p_import_id
                          and q.revision in (current_rev, preview) and q.card_id = p_question_id
                          and q.answer = p_answer);
    end if;
    update public.personality_question_signals set changed_at = clock_timestamp()
     where user_id = owner_id and import_id = p_import_id;
    return true;
end;
$$;
notify pgrst, 'reload schema';
commit;
