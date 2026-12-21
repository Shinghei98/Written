-- A swipe labels the card that was delivered. Its evidence and the model
-- that proposed it may change even if the wording is identical. Snapshot
-- the worker's private receipt when accepting the response, under the same
-- connection lock as publication. Keep unbound and historical cards NULL.
-- Both tables already use RLS and cascade on Personality disconnect.
begin;
set local lock_timeout = '3s';

alter table private.personality_questions add column if not exists provenance jsonb;
alter table private.personality_response_history add column if not exists provenance jsonb
    check (provenance is null or origin = 'live');

-- A later model run cannot supply a missing receipt or relabel an old
-- receipt. Concept corrections use the separate alias table as before.
create or replace function private.protect_personality_receipt() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    raise exception 'A recorded Personality receipt cannot be changed' using errcode = '23514';
end;
$$;
revoke all on function private.protect_personality_receipt() from public, anon, authenticated;
create or replace trigger protect_personality_receipt
    before update on private.personality_response_history
    for each row when (old.provenance is not null or new.provenance is not null)
    execute function private.protect_personality_receipt();

-- Capture the response in the same transaction as the accepted tap. Retrying
-- a lost acknowledgement does not issue a second update or rewrite history.
create or replace function private.remember_personality_response() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    insert into private.personality_response_history
        (user_id,import_id,question_id,question,concept_key,response,answered_at,provenance)
    values (new.user_id,new.import_id,new.question_id,new.question,
            coalesce((select a.concept_key from private.personality_concept_aliases a
                       where a.user_id = new.user_id and a.question_id = new.question_id),new.concept_key),
            case when new.neutral_at is not null then 'neutral' when new.answer then 'yes' else 'no' end,
            coalesce(new.answered_at,new.neutral_at),new.provenance);
    return new;
end;
$$;
revoke all on function private.remember_personality_response() from public, anon, authenticated;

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

    -- Omission is the legacy protocol. Reject explicit nulls, incomplete
    -- receipts and swapped cards before touching aliases or the current deck.
    -- The worker computes the canonical digest and the exporter rechecks it.
    if exists (
        select from jsonb_array_elements(p_cards) as a(item)
          cross join lateral (values (item->'provenance')) as p(v)
         where item ? 'provenance' and (
             jsonb_typeof(v) is distinct from 'object'
             or not v @> jsonb_build_object(
                 'schema','written-swipe-v1','owner',p_owner,'import_id',p_import_id,
                 'revision',p_revision,'prediction_sha256',p_digest,'question_id',item->>'id',
                 'wording_sha256',encode(sha256(convert_to(item->>'question','UTF8')),'hex'))
             or (v ? 'concept_key' and v->'concept_key' is distinct from item->'concept_key')
             or (v ? 'skip_if_yes' and v->'skip_if_yes' is distinct from coalesce(item->'skip_if_yes','[]'::jsonb))
             or (v ? 'stage' and case when p_digest is null then v->'stage' <> '"preview"'::jsonb
                                      else v->'stage' not in ('"sealed"'::jsonb,'"refresh"'::jsonb) end)
             or jsonb_typeof(v->'receipt') is distinct from 'string'
             or v->>'receipt' !~ '^[0-9a-f]{64}$'
             or jsonb_typeof(v->'model') is distinct from 'string'
             or v->>'model' !~ '[^[:space:]]'
             or case when jsonb_typeof(v->'evidence_ids') is distinct from 'array' then true
                     else v->'evidence_ids' = '[]'::jsonb or exists (
                         select from jsonb_array_elements(v->'evidence_ids') e(id)
                          group by e.id having count(*) > 1 or jsonb_typeof(e.id) <> 'string'
                             or e.id #>> '{}' !~ '[^[:space:]]'
                     ) end
         )
    ) then return false; end if;

    -- Repeated identical entries are harmless. A bound card must identify
    -- just one receipt and that receipt must belong to just one card.
    if exists (
        select from jsonb_array_elements(p_cards) as a(item)
         group by item->>'id' having bool_or(item ? 'provenance') and count(distinct item) > 1
    ) or exists (
        select from jsonb_array_elements(p_cards) as a(item) where item ? 'provenance'
         group by item->'provenance'->>'receipt' having count(distinct item->>'id') > 1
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
               item->>'concept_key' as concept, item->'provenance' as provenance,
               array(select jsonb_array_elements_text(item->'skip_if_yes')) as parents
          from jsonb_array_elements(p_cards) with ordinality as a(item,ord)
         order by item->>'id', ord
    )
    insert into private.personality_questions as q
        (user_id, import_id, revision, prediction_sha256, question_id, card_id, ordinal, question,
         skip_if_yes, concept_key, provenance)
    select p_owner, p_import_id, p_revision, p_digest, id,
           -- A fresh opaque token also prevents A -> B -> A and removal
           -- followed by reinsertion from reviving an obsolete device tap.
           'Q' || left(replace(gen_random_uuid()::text,'-',''),24),
           ord::integer, wording, parents, concept, provenance
      from incoming
    on conflict (user_id, question_id) do update
       set revision = excluded.revision, prediction_sha256 = excluded.prediction_sha256,
           -- Preserve retries and reordering, including a legacy handoff.
           -- A bound preview carries a different receipt from the seal.
           card_id = case when q.revision in (preview, excluded.revision)
                            and q.question = excluded.question
                            and q.provenance is not distinct from excluded.provenance
                          then q.card_id else excluded.card_id end,
           ordinal = excluded.ordinal, question = excluded.question, skip_if_yes = excluded.skip_if_yes,
           concept_key = excluded.concept_key, provenance = excluded.provenance
     where q.answer is null and q.neutral_at is null
       and (q.revision, q.question, q.prediction_sha256, q.ordinal, q.skip_if_yes, q.concept_key, q.provenance)
           is distinct from (excluded.revision, excluded.question, excluded.prediction_sha256,
                             excluded.ordinal, excluded.skip_if_yes, excluded.concept_key, excluded.provenance);

    insert into public.personality_question_signals(user_id,import_id)
    values (p_owner,p_import_id)
    on conflict (user_id) do update
       set import_id = excluded.import_id, changed_at = clock_timestamp();
    return true;
end;
$$;
revoke all on function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
    from public, anon, authenticated;

commit;
