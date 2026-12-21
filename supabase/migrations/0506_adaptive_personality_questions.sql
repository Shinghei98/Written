-- An accepted broad preference can make a narrower follow-up redundant.
-- Preserve the original cards and their evidence. A hidden card has no
-- answer, and a declined or neutral parent says nothing about its children.
-- Keep "I don't care" as a distinct response without asserting truth or
-- falsehood. Save semantic IDs across preview and seal, but expose only
-- scoped tap tokens.
begin;
set local lock_timeout = '3s';

alter table private.personality_questions
    add column if not exists skip_if_yes text[] not null default '{}',
    add column if not exists neutral_at timestamptz check (neutral_at is null or answer is null);

-- Keep all three responses through a revision change on the same import.
create or replace function private.clear_personality_questions() returns trigger
language plpgsql security invoker set search_path = '' as $$
declare
    preview text := private.personality_preview_revision(new.user_id);
begin
    delete from private.personality_questions
     where user_id = new.user_id and (import_id <> new.import_id
          or (answer is null and neutral_at is null and revision not in (new.revision, preview)));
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
            or (item ? 'skip_if_yes' and jsonb_typeof(item->'skip_if_yes') <> 'array')
    ) then return false; end if;

    -- Serialize with an incoming answer, reconnect and the final receipt.
    perform from public.source_connections
     where user_id = p_owner and source = 'chatgpt' for update;
    if not found or p_revision is null then return false; end if;
    select s.input_revision, s.fingerprint, s.preview into snapshot, receipt, preview
      from private.personality_question_scope(p_owner,p_import_id,p_revision) s;
    if not found or receipt is distinct from p_digest then return false; end if;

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

    -- The worker flattens ancestors and presents parents first. Any edge
    -- must point backward or to a retained answer for this exact import.
    -- Check before replacing any rows, under the same lock as a swipe.
    if exists (
        with incoming as materialized (
            select distinct on (item->>'id') item->>'id' as id, item->'skip_if_yes' as parents, ord
              from jsonb_array_elements(p_cards) with ordinality as a(item,ord)
             order by item->>'id', ord
        ), links as (
            select c.ord, p.id, count(*) over (partition by c.ord,p.id) as occurrences
              from incoming c cross join lateral jsonb_array_elements_text(c.parents) p(id)
        )
        select from links l left join incoming parent on parent.id = l.id
         where l.id is null or l.id !~ '^Q[0-9a-f]{24}$' or l.occurrences > 1
            or parent.ord >= l.ord
            or (parent.id is null and not exists (
                select from private.personality_questions q
                 where q.user_id = p_owner and q.import_id = p_import_id
                   and q.question_id = l.id and (q.answer is not null or q.neutral_at is not null)
            ))
    ) then return false; end if;

    delete from private.personality_questions q
     where q.user_id = p_owner and (q.import_id <> p_import_id or
           (q.answer is null and q.neutral_at is null and not exists (
               select from jsonb_array_elements(p_cards) as a(item) where item->>'id' = q.question_id
           )));
    with incoming as (
        select distinct on (item->>'id') item->>'id' as id, item->>'question' as wording, ord,
               array(select jsonb_array_elements_text(item->'skip_if_yes')) as parents
          from jsonb_array_elements(p_cards) with ordinality as a(item,ord)
         order by item->>'id', ord
    )
    insert into private.personality_questions as q
        (user_id, import_id, revision, prediction_sha256, question_id, card_id, ordinal, question, skip_if_yes)
    select p_owner, p_import_id, p_revision, p_digest, id,
           'Q' || left(encode(sha256(convert_to(jsonb_build_array(
               p_owner, p_import_id, p_revision, id, wording)::text,'UTF8')), 'hex'),24),
           ord::integer, wording, parents
      from incoming
    on conflict (user_id, question_id) do update
       set revision = excluded.revision, prediction_sha256 = excluded.prediction_sha256,
           -- Preserve a pending tap across an unchanged preview-to-full handoff.
           card_id = case when q.revision in (preview, excluded.revision)
                            and q.question = excluded.question then q.card_id else excluded.card_id end,
           ordinal = excluded.ordinal, question = excluded.question, skip_if_yes = excluded.skip_if_yes
     where q.answer is null and q.neutral_at is null
       and (q.revision, q.question, q.prediction_sha256, q.ordinal, q.skip_if_yes)
           is distinct from (excluded.revision, excluded.question, excluded.prediction_sha256,
                             excluded.ordinal, excluded.skip_if_yes);

    insert into public.personality_question_signals(user_id,import_id)
    values (p_owner,p_import_id)
    on conflict (user_id) do update
       set import_id = excluded.import_id, changed_at = clock_timestamp();
    return true;
end;
$$;
revoke all on function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
    from public, anon, authenticated;

-- Changing the table return type requires recreating the RPC and grants.
drop function api.personality_questions(uuid);
create function api.personality_questions(p_import_id uuid)
returns table (id text, question text, "position" integer, skip_if_yes text[])
language sql stable security definer set search_path = '' as $$
    -- One scope check per pending batch, none for an empty deck.
    with pending as materialized (
        select q.revision, q.prediction_sha256, q.card_id, q.question, q.ordinal,
               array(
                   select parent.card_id
                     from unnest(q.skip_if_yes) with ordinality as link(id,ord)
                     join private.personality_questions parent
                       on parent.user_id = q.user_id and parent.import_id = q.import_id
                      and parent.question_id = link.id
                    where parent.answer is null and parent.neutral_at is null and parent.revision = q.revision
                      and parent.prediction_sha256 is not distinct from q.prediction_sha256
                    order by link.ord
               ) as parents
          from private.personality_questions q
         where q.user_id = (select auth.uid()) and q.import_id = p_import_id
           and q.answer is null and q.neutral_at is null
           and not exists (
               select from private.personality_questions parent
                where parent.user_id = q.user_id and parent.import_id = q.import_id
                  and parent.question_id = any(q.skip_if_yes) and parent.answer
           )
    ), batches as materialized (
        select r.revision, s.fingerprint
          from (select revision, bool_or(prediction_sha256 is null) as open_batch
                  from pending group by revision) r
          cross join lateral private.personality_question_scope(
              auth.uid(),p_import_id,case when r.open_batch then r.revision end
          ) s
         where r.revision = s.input_revision or (s.fingerprint is null and r.revision = s.preview)
    )
    select q.card_id, q.question, q.ordinal, q.parents
      from pending q join batches b on q.revision = b.revision
       and q.prediction_sha256 is not distinct from b.fingerprint
     order by q.ordinal
$$;
revoke all on function api.personality_questions(uuid) from public, anon;
grant execute on function api.personality_questions(uuid) to authenticated;

-- Both RPCs use one lock and the same stale-card checks. Only the dedicated
-- neutral RPC passes NULL here. A missing boolean on an old client is invalid.
create or replace function private.record_personality_response(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    current_rev text;
    preview text;
    digest text;
begin
    if owner_id is null or p_question_id is null then return false; end if;
    perform from public.source_connections
     where user_id = owner_id and source = 'chatgpt' for update;
    if not found then return false; end if;
    select s.input_revision, s.fingerprint, s.preview into current_rev, digest, preview
      from private.personality_questions q
      cross join lateral private.personality_question_scope(
          owner_id,p_import_id,case when q.prediction_sha256 is null then q.revision end
      ) s
     where q.user_id = owner_id and q.import_id = p_import_id and q.card_id = p_question_id;
    if not found then return false; end if;
    update private.personality_questions q
       set answer = p_answer,
           answered_at = case when p_answer is not null then clock_timestamp() end,
           neutral_at = case when p_answer is null then clock_timestamp() end
     where q.user_id = owner_id and q.import_id = p_import_id and q.card_id = p_question_id
       and (q.revision = current_rev or (digest is null and q.revision = preview))
       and q.prediction_sha256 is not distinct from digest
       and q.answer is null and q.neutral_at is null
       -- An older client or another device may still have the card on screen.
       and not exists (
           select from private.personality_questions parent
            where parent.user_id = q.user_id and parent.import_id = q.import_id
              and parent.question_id = any(q.skip_if_yes) and parent.answer
       );
    if not found then
        -- Retry after a lost acknowledgment, including across finalization.
        return exists (select from private.personality_questions q
                        where q.user_id = owner_id and q.import_id = p_import_id
                          and q.revision in (current_rev, preview) and q.card_id = p_question_id
                          and (q.answer = p_answer or (p_answer is null and q.neutral_at is not null)));
    end if;
    update public.personality_question_signals set changed_at = clock_timestamp()
     where user_id = owner_id and import_id = p_import_id;
    return true;
end;
$$;
revoke all on function private.record_personality_response(uuid,text,boolean) from public, anon, authenticated;

create or replace function api.answer_personality_question(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language sql volatile security definer set search_path = '' as $$
    select case when p_answer is null then false
                else private.record_personality_response(p_import_id,p_question_id,p_answer) end
$$;

create or replace function api.neutral_personality_question(p_import_id uuid, p_question_id text)
returns boolean language sql volatile security definer set search_path = '' as $$
    select private.record_personality_response(p_import_id,p_question_id,null)
$$;
revoke all on function api.neutral_personality_question(uuid,text) from public, anon;
grant execute on function api.neutral_personality_question(uuid,text) to authenticated;

notify pgrst, 'reload schema';
commit;
