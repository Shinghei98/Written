-- A Personality import only owns the delivery queue. Replace it freely while
-- retaining actual swipes with the owner and concept they concerned. New
-- devices, old clients, early deliveries and receipts share the same filter.
-- Concept IDs and answers stay private. Removing the Personality connection
-- or account still deletes these records through the existing cascade.
begin;
set local lock_timeout = '3s';

-- The table change also serializes the initial copy with concurrent swipes.
alter table private.personality_questions
    add column if not exists concept_key text check (concept_key ~ '^C[0-9a-f]{32}$');

create table if not exists private.personality_response_history (
    user_id uuid not null,
    source text not null default 'chatgpt' check (source = 'chatgpt'),
    import_id uuid not null,
    question_id text not null check (question_id ~ '^Q[0-9a-f]{24}$'),
    question text check (length(question) between 1 and 160 and right(question,1) = '?'),
    concept_key text check (concept_key ~ '^C[0-9a-f]{32}$'),
    response text not null check (response in ('yes','no','neutral')),
    answered_at timestamptz, -- old exports may lack a reliable timestamp
    origin text not null default 'live' check (btrim(origin) <> ''),
    primary key (user_id, import_id, question_id),
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade
);

-- A corrected mapping can be applied without changing the answer, the text
-- seen by the person or the original concept recorded alongside it.
create table if not exists private.personality_concept_aliases (
    user_id uuid not null,
    source text not null default 'chatgpt' check (source = 'chatgpt'),
    question_id text not null check (question_id ~ '^Q[0-9a-f]{24}$'),
    concept_key text not null check (concept_key ~ '^C[0-9a-f]{32}$'),
    primary key (user_id,question_id),
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade
);

-- A card can be retired in just one deck without inventing an answer.
create table if not exists private.personality_question_deferrals (
    user_id uuid not null,
    source text not null default 'chatgpt' check (source = 'chatgpt'),
    import_id uuid not null,
    question_id text not null check (question_id ~ '^Q[0-9a-f]{24}$'),
    primary key (user_id,import_id,question_id),
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade
);

alter table private.personality_response_history enable row level security;
alter table private.personality_concept_aliases enable row level security;
alter table private.personality_question_deferrals enable row level security;
revoke all on private.personality_response_history, private.personality_concept_aliases,
              private.personality_question_deferrals from public, anon, authenticated;

-- Bind recovered concept IDs to their original question even when a legacy
-- worker later submits that exact question without a concept key.
create or replace function private.remember_personality_concept() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values (new.user_id,new.question_id,new.concept_key)
    on conflict (user_id,question_id) do nothing;
    return new;
end;
$$;
revoke all on function private.remember_personality_concept() from public, anon, authenticated;
create or replace trigger remember_personality_concept
    after insert on private.personality_response_history
    for each row when (new.concept_key is not null)
    execute function private.remember_personality_concept();

insert into private.personality_response_history
    (user_id,import_id,question_id,question,concept_key,response,answered_at,origin)
select user_id, import_id, question_id, question, concept_key,
       case when neutral_at is not null then 'neutral' when answer then 'yes' else 'no' end,
       coalesce(answered_at,neutral_at), 'backfill'
  from private.personality_questions
 where answer is not null or neutral_at is not null
on conflict (user_id,import_id,question_id) do nothing;

-- Capture the response in the same transaction as the accepted tap. Retrying
-- a lost acknowledgement does not issue a second update or rewrite history.
create or replace function private.remember_personality_response() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    insert into private.personality_response_history
        (user_id,import_id,question_id,question,concept_key,response,answered_at)
    values (new.user_id,new.import_id,new.question_id,new.question,
            coalesce((select a.concept_key from private.personality_concept_aliases a
                       where a.user_id = new.user_id and a.question_id = new.question_id),new.concept_key),
            case when new.neutral_at is not null then 'neutral' when new.answer then 'yes' else 'no' end,
            coalesce(new.answered_at,new.neutral_at));
    return new;
end;
$$;
revoke all on function private.remember_personality_response() from public, anon, authenticated;
create or replace trigger remember_personality_response
    after insert or update of answer,neutral_at on private.personality_questions
    for each row when (new.answer is not null or new.neutral_at is not null)
    execute function private.remember_personality_response();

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
            or (item ? 'concept_key' and (
                jsonb_typeof(item->'concept_key') is distinct from 'string'
                or item->>'concept_key' !~ '^C[0-9a-f]{32}$'))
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

    -- Register a first spelling without overwriting a verified alias.
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    select p_owner, item->>'id', item->>'concept_key'
      from jsonb_array_elements(p_cards) as a(item)
     where item ? 'concept_key'
    on conflict (user_id,question_id) do nothing;

    delete from private.personality_questions q
     where q.user_id = p_owner and (q.import_id <> p_import_id or
           (q.answer is null and q.neutral_at is null and not exists (
               select from jsonb_array_elements(p_cards) as a(item) where item->>'id' = q.question_id
           )));
    with incoming as (
        select distinct on (item->>'id') item->>'id' as id, item->>'question' as wording, ord,
               item->>'concept_key' as concept,
               array(select jsonb_array_elements_text(item->'skip_if_yes')) as parents
          from jsonb_array_elements(p_cards) with ordinality as a(item,ord)
         order by item->>'id', ord
    )
    insert into private.personality_questions as q
        (user_id, import_id, revision, prediction_sha256, question_id, card_id, ordinal, question, skip_if_yes, concept_key)
    select p_owner, p_import_id, p_revision, p_digest, id,
           'Q' || left(encode(sha256(convert_to(jsonb_build_array(
               p_owner, p_import_id, p_revision, id, wording)::text,'UTF8')), 'hex'),24),
           ord::integer, wording, parents, concept
      from incoming
    on conflict (user_id, question_id) do update
       set revision = excluded.revision, prediction_sha256 = excluded.prediction_sha256,
           -- Preserve a pending tap across an unchanged preview-to-full handoff.
           card_id = case when q.revision in (preview, excluded.revision)
                            and q.question = excluded.question then q.card_id else excluded.card_id end,
           ordinal = excluded.ordinal, question = excluded.question, skip_if_yes = excluded.skip_if_yes,
           concept_key = excluded.concept_key
     where q.answer is null and q.neutral_at is null
       and (q.revision, q.question, q.prediction_sha256, q.ordinal, q.skip_if_yes, q.concept_key)
           is distinct from (excluded.revision, excluded.question, excluded.prediction_sha256,
                             excluded.ordinal, excluded.skip_if_yes, excluded.concept_key);

    insert into public.personality_question_signals(user_id,import_id)
    values (p_owner,p_import_id)
    on conflict (user_id) do update
       set import_id = excluded.import_id, changed_at = clock_timestamp();
    return true;
end;
$$;
revoke all on function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
    from public, anon, authenticated;

-- Resolve the latest response for each concept. Older records without a
-- concept or timestamp remain valid for their exact wording. On an unknown
-- tie only unanimous Yes can suppress a conditional follow-up. A deferred
-- question has no response and cannot affect its descendants.
create or replace function private.visible_personality_questions(p_owner uuid, p_import_id uuid)
returns table (card_id text, question text, ordinal integer, parents text[],
               revision text, prediction_sha256 text)
language sql stable security invoker set search_path = '' as $$
    with history as (
        select coalesce(a.concept_key,h.concept_key,h.question_id) as concept,
               h.response, dense_rank() over (
                   partition by coalesce(a.concept_key,h.concept_key,h.question_id)
                   order by h.answered_at desc nulls last
               ) as recency
          from private.personality_response_history h
          left join private.personality_concept_aliases a using (user_id,question_id)
         where h.user_id = p_owner
    ), latest as (
        select concept, bool_and(response = 'yes') as confirmed
          from history where recency = 1 group by concept
    ), cards as materialized (
        select q.question_id, q.card_id, q.question, q.ordinal, q.skip_if_yes,
               q.revision, q.prediction_sha256, coalesce(a.concept_key,q.concept_key,q.question_id) as concept,
               h.confirmed, q.answer is null and q.neutral_at is null as unanswered,
               d.question_id is not null as deferred
          from private.personality_questions q
          left join private.personality_concept_aliases a using (user_id,question_id)
          left join latest h on h.concept = coalesce(a.concept_key,q.concept_key,q.question_id)
          left join private.personality_question_deferrals d
                 on (d.user_id,d.import_id,d.question_id) = (q.user_id,q.import_id,q.question_id)
         where q.user_id = p_owner and q.import_id = p_import_id
    ), links as materialized (
        select child.card_id, parent.concept, parent.confirmed, link.ord
          from cards child
          cross join lateral unnest(child.skip_if_yes) with ordinality as link(id,ord)
          join cards parent on parent.question_id = link.id
    ), visible as materialized (
        select distinct on (c.concept) c.*
          from cards c
         where c.unanswered and c.confirmed is null
           and not exists (select from cards d where d.deferred and d.concept = c.concept)
           and not exists (select from links l where l.card_id = c.card_id and l.confirmed)
         order by c.concept,c.ordinal,c.card_id
    )
    select v.card_id,v.question,v.ordinal,
           array(
               select p.card_id
                 from links l join visible p on p.concept = l.concept
                where l.card_id = v.card_id and p.ordinal < v.ordinal
                  and p.revision = v.revision
                  and p.prediction_sha256 is not distinct from v.prediction_sha256
                group by p.card_id order by min(l.ord)
           ),
           v.revision,v.prediction_sha256
      from visible v
$$;
revoke all on function private.visible_personality_questions(uuid,uuid) from public, anon, authenticated;

create or replace function api.personality_questions(p_import_id uuid)
returns table (id text, question text, "position" integer, skip_if_yes text[])
language sql stable security definer set search_path = '' as $$
    -- Both API reads and writes check the same visible queue, in addition
    -- to the original authorization, revision and receipt checks from 0506.
    with pending as materialized (
        select * from private.visible_personality_questions(auth.uid(),p_import_id)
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
       and exists (
           select from private.visible_personality_questions(owner_id,p_import_id) v
            where v.card_id = q.card_id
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

notify pgrst, 'reload schema';
commit;
