-- Stage independently verified nonphoto questions before Personality exists.
-- The import transaction gives the cards their actual receipts and reuses the
-- normal preview admission, history, evidence and dependency checks.
begin;
set local lock_timeout = '3s';

create table if not exists private.personality_staged_previews (
    user_id uuid not null references public.users(id) on delete cascade,
    sources text[] not null check (cardinality(sources)>0),
    packet text not null,
    version text not null check (version ~ '^[0-9a-f]{64}$'),
    cards jsonb not null check (jsonb_typeof(cards)='array'),
    items jsonb not null check (jsonb_typeof(items)='array'),
    expires_at timestamptz not null,
    activated_import_id uuid,
    activated_revision text,
    primary key (user_id,sources,packet)
);
alter table private.personality_staged_previews enable row level security;
revoke all on private.personality_staged_previews from public,anon,authenticated;

-- Raw rows can be edited or removed without touching a connection timestamp.
-- One random generation per changed owner/source and SQL statement. Existing
-- accounts use a null generation until the first write. No evidence backfill.
create table if not exists private.personality_source_generations (
    user_id uuid not null references public.users(id) on delete cascade,
    source text not null,
    generation uuid not null default gen_random_uuid(),
    primary key(user_id,source)
);
alter table private.personality_source_generations enable row level security;
revoke all on private.personality_source_generations from public,anon,authenticated;

create or replace function private.invalidate_personality_source(p_owner uuid,p_source text)
returns void language plpgsql security invoker set search_path = '' as $$
begin
    if p_source in ('user','photos','chatgpt','claude','gemini')
       or not exists(select from public.users where id=p_owner) then return; end if;
    insert into private.personality_source_generations(user_id,source)
    values(p_owner,p_source) on conflict(user_id,source)
        do update set generation=excluded.generation;

    delete from private.personality_staged_previews
     where user_id=p_owner and p_source=any(sources);

    -- Withdrawing a parent must not turn its pending children into ungated
    -- questions. Retain actual answers, immutable receipts and sealed results.
    with recursive pending as (
        select q.question_id from private.personality_questions q
         where q.user_id=p_owner and q.prediction_sha256 is null
           and q.answer is null and q.neutral_at is null
           and (q.provenance->'dependencies') ? p_source
        union
        select p.question_id from pending x join private.personality_card_policies p
          on p.user_id=p_owner and p.prediction_sha256 is null
         and (p.policy->>'requires_yes'=x.question_id
              or (p.policy->'requires_any_yes') ? x.question_id
              or x.question_id=any(p.skip_if_yes))
    ), withdrawn as (
        delete from private.personality_questions q using pending d
         where q.user_id=p_owner and q.question_id=d.question_id
           and q.prediction_sha256 is null and q.answer is null and q.neutral_at is null
        returning q.import_id,q.question_id,q.provenance->>'receipt' as receipt
    )
    delete from private.personality_question_evidence e using withdrawn w
     where e.user_id=p_owner and (e.import_id,e.question_id,e.receipt)=(w.import_id,w.question_id,w.receipt)
       and not exists(select from private.personality_response_history h
           where (h.user_id,h.import_id,h.question_id)=(e.user_id,e.import_id,e.question_id)
             and h.provenance->>'receipt'=e.receipt);
end;
$$;
revoke all on function private.invalidate_personality_source(uuid,text) from public,anon,authenticated;

create or replace function private.touch_personality_inputs()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
    if tg_table_name='distilled_records' then
        perform private.invalidate_personality_source(k.user_id,k.source)
          from (select distinct user_id,source from changed
                 where source not in ('user','photos','chatgpt','claude','gemini')) k
          order by k.user_id,k.source;
        if tg_op='UPDATE' then
            perform private.invalidate_personality_source(k.user_id,k.source)
              from (select user_id,source from prior except select user_id,source from changed) k
              order by k.user_id,k.source;
        end if;
    else
        perform private.invalidate_personality_source(k.user_id,'twitter')
          from (select distinct user_id from changed) k order by k.user_id;
        if tg_op='UPDATE' then
            perform private.invalidate_personality_source(k.user_id,'twitter')
              from (select user_id from prior except select user_id from changed) k order by k.user_id;
        end if;
    end if;
    return null;
end;
$$;
revoke all on function private.touch_personality_inputs() from public,anon,authenticated;

do $install$
declare t text;
begin
    foreach t in array array['distilled_records','x_replay_archives','x_replay_archive_pages'] loop
        execute format('create or replace trigger personality_inputs_insert after insert on public.%I
            referencing new table as changed for each statement execute function private.touch_personality_inputs()',t);
        execute format('create or replace trigger personality_inputs_delete after delete on public.%I
            referencing old table as changed for each statement execute function private.touch_personality_inputs()',t);
        execute format('create or replace trigger personality_inputs_update after update on public.%I
            referencing old table as prior new table as changed
            for each statement execute function private.touch_personality_inputs()',t);
    end loop;
end;
$install$;

-- Compare to the stamp captured in the same snapshot as worker verification.
-- A missing or revoked dependency cannot authorize a staged preview. Scope
-- excludes the Personality reply, in-flight photos and unrelated connections.
create or replace function private.personality_source_version(p_owner uuid,p_sources text[])
returns text language sql stable strict security invoker set search_path = '' set timezone = 'UTC' as $$
    with links as materialized (
        select c.source,to_jsonb(c) as link,v.generation
          from public.source_connections c
          left join private.personality_source_generations v using(user_id,source)
         where c.user_id=p_owner and c.source=any(p_sources)
           and c.source not in ('user','photos','chatgpt','claude','gemini')
    ), controls as materialized (
        select name,owner_id,version from storage.objects
         where bucket_id='library-photos'
           and name in (p_owner::text||'/internal-import.json',p_owner::text||'/recall-consent.json')
    )
    select encode(sha256(convert_to(jsonb_build_array(
        'verified-sources-v1',p_owner,
        (select jsonb_agg(jsonb_build_array(name,owner_id,version) order by name collate "C") from controls),
        (select jsonb_agg(jsonb_build_array(link,generation) order by source collate "C") from links),
        -- The count changes on time-based expiry even if there was no write.
        case when 'youtube'=any(p_sources) then (
             select count(*) from public.summary_distilled_records r
              where r.user_id=p_owner and r.source='youtube' and r.removed_at is null
                and r.collected_at>statement_timestamp()-interval '30 days'
        ) end
    )::text,'UTF8')),'hex')
    where cardinality(p_sources)>0 and (select count(*) from links)=cardinality(p_sources)
      and private.profile_test_eligible(p_owner)
      and exists(select from controls where name=p_owner::text||'/internal-import.json')
      and not exists(select from controls where owner_id is distinct from p_owner::text or version is null)
      and (not ('twitter'=any(p_sources)) or exists(
           select from private.x_replay_config where id and enabled and compliance_url is not null))
      -- Mirrored libraries must be reviewed together when both are present.
      and (not p_sources && array['apple_music','music_library'] or not exists(
           select from public.source_connections c where c.user_id=p_owner
            and c.source in ('apple_music','music_library') and not c.source=any(p_sources)));
$$;
revoke all on function private.personality_source_version(uuid,text[]) from public,anon,authenticated;

-- Mirror swipe_receipts.digest. Swipe v1 uses integer counts and decimal
-- strings for graph scores. UTF-8 byte order matches Python Unicode order.
create or replace function private.personality_receipt_json(p_value jsonb)
returns text language plpgsql immutable strict security invoker set search_path='' as $$
begin
    case jsonb_typeof(p_value)
    when 'object' then
        return (select '{'||coalesce(string_agg(to_jsonb(k)::text||':'||
                     private.personality_receipt_json(v),',' order by k collate "C"),'')||'}'
                  from jsonb_each(p_value) as e(k,v));
    when 'array' then
        return (select '['||coalesce(string_agg(private.personality_receipt_json(v),
                     ',' order by n),'')||']'
                  from jsonb_array_elements(p_value) with ordinality as e(v,n));
    else
        return p_value::text;
    end case;
end;
$$;
revoke all on function private.personality_receipt_json(jsonb) from public,anon,authenticated;

create or replace function private.bind_personality_preview(
    p_owner uuid, p_import_id uuid, p_revision text, p_template jsonb
) returns jsonb language plpgsql immutable strict security invoker set search_path='' as $$
declare
    proof jsonb;
begin
    if p_revision !~ '^[0-9a-f]{64}$' or jsonb_typeof(p_template)<>'object'
       or p_template ?| array['import_id','revision','receipt']
       or not (p_template @> jsonb_build_object('schema','written-swipe-v1',
              'owner',p_owner,'stage','preview','prediction_sha256',null)) then
        return null;
    end if;
    proof := p_template || jsonb_build_object('import_id',p_import_id,'revision',p_revision);
    return proof || jsonb_build_object('receipt',
        encode(sha256(convert_to(private.personality_receipt_json(proof),'UTF8')),'hex'));
end;
$$;
revoke all on function private.bind_personality_preview(uuid,uuid,text,jsonb)
    from public,anon,authenticated;

-- Private worker only. There is no client-supplied queue or swipe token.
-- Each group includes the complete ordered dependency graph for its sources.
create or replace function private.stage_personality_preview(
    p_owner uuid,p_sources text[],p_version text,p_cards jsonb,p_items jsonb,p_packet text default 'primary'
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    if p_owner is null or p_version is null or p_packet is null
       or (p_packet<>'primary' and p_packet !~ '^[0-9a-f]{64}$')
       or coalesce(cardinality(p_sources),0)=0
       or p_sources is distinct from array(
           select distinct s collate "C" from unnest(p_sources) a(s)
            where s not in ('photos','chatgpt','user','claude','gemini') order by 1)
       or jsonb_typeof(p_cards) is distinct from 'array'
       or jsonb_typeof(p_items) is distinct from 'array'
    then return false; end if;
    if jsonb_array_length(p_cards)<>jsonb_array_length(p_items)
        or exists (select from jsonb_array_elements(p_cards) a(c) group by c->>'id' having count(*)>1)
        or exists (
            select from jsonb_array_elements(p_cards) with ordinality a(c,n)
              join jsonb_array_elements(p_items) with ordinality b(i,n) using(n)
              cross join lateral (values(c->'provenance')) f(proof)
             where c->>'id' is null or c->>'id' is distinct from i->>'id'
                or c->>'policy_version' is distinct from 'written-card-policy-v2'
                or c->'sources' is distinct from to_jsonb(p_sources)
                or proof->'dependencies' is distinct from c->'sources'
                or proof ?| array['import_id','revision','receipt']
                or (proof @> jsonb_build_object(
                      'schema','written-swipe-v1','owner',p_owner,'stage','preview',
                      'question_id',c->>'id','concept_key',c->>'concept_key','prediction_sha256',null
                   )) is not true
                or jsonb_typeof(i->'evidence') is distinct from 'array'
                or to_jsonb(private.personality_evidence_ids(i->'evidence')) is distinct from proof->'evidence_ids'
                or exists (select from jsonb_array_elements(i->'evidence') r(e)
                            where ((e->>'source')=any(p_sources)) is not true)
        )
    then return false; end if;

    if private.personality_source_version(p_owner,p_sources) is distinct from p_version then
        return false;
    end if;
    delete from private.personality_staged_previews
     where user_id=p_owner and (expires_at<=now() or (sources=p_sources and (version<>p_version or (packet=p_packet and p_cards='[]'))));
    if p_cards<>'[]' then
        insert into private.personality_staged_previews as old_group(user_id,sources,packet,version,cards,items,expires_at)
        values(p_owner,p_sources,p_packet,p_version,p_cards,p_items,now()+interval '24 hours')
        on conflict(user_id,sources,packet) do update
           set version=excluded.version,cards=excluded.cards,items=excluded.items,expires_at=excluded.expires_at,
               activated_import_id=case when (old_group.cards,old_group.items)=(excluded.cards,excluded.items)
                                        then old_group.activated_import_id end,
               activated_revision=case when (old_group.cards,old_group.items)=(excluded.cards,excluded.items)
                                       then old_group.activated_revision end;
    end if;
    return true;
end;
$$;
revoke all on function private.stage_personality_preview(uuid,text[],text,jsonb,jsonb,text)
    from public,anon,authenticated;

create or replace function private.forget_staged_personality_source()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
    delete from private.personality_staged_previews
     where user_id=old.user_id and
           (old.source=any(sources) or (tg_op='DELETE' and old.source='chatgpt'));
    return null;
end;
$$;
revoke all on function private.forget_staged_personality_source() from public,anon,authenticated;
create or replace trigger forget_staged_personality_source
    after update or delete on public.source_connections for each row
    when (old.source not in ('user','photos'))
    execute function private.forget_staged_personality_source();

-- Shared by the upload trigger and worker. Repeated wakes reuse the
-- previous activation only for exactly the same group and bound revision.
create or replace function private.activate_personality_previews(p_owner uuid,p_import_id uuid)
returns integer language plpgsql security invoker set search_path = '' as $$
declare
    entry record;
    rev text;
    delivery jsonb;
    displays jsonb;
    active integer := 0;
begin
    if p_import_id is null or not exists(
        select from private.personality_staged_previews where user_id=p_owner
    ) then return 0; end if;
    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found then return 0; end if;
    rev := private.personality_preview_revision(p_owner);
    if not exists (select from private.personality_question_scope(p_owner,p_import_id,rev)
                    where preview=rev and fingerprint is null) then return 0; end if;
    for entry in select * from private.personality_staged_previews where user_id=p_owner
                  order by cardinality(sources),sources,(packet='primary') desc,packet for update
    loop
        begin
            if entry.expires_at<=clock_timestamp() or
               entry.version is distinct from private.personality_source_version(p_owner,entry.sources)
            then
                delete from private.personality_staged_previews
                 where user_id=p_owner and sources=entry.sources and packet=entry.packet;
                continue;
            end if;
            if entry.activated_import_id=p_import_id and entry.activated_revision=rev then
                active := active+1;
                continue;
            end if;
            with bound as materialized (
                select c,i,n,private.bind_personality_preview(p_owner,p_import_id,rev,c->'provenance') proof
                  from jsonb_array_elements(entry.cards) with ordinality a(c,n)
                  join jsonb_array_elements(entry.items) with ordinality b(i,n) using(n)
            )
            select jsonb_agg(c||jsonb_build_object('provenance',proof) order by n),
                   jsonb_agg(jsonb_build_object('receipt',proof->>'receipt','evidence',i->'evidence') order by n)
              into delivery, displays from bound;
            if private.merge_personality_preview(p_owner,p_import_id,rev,delivery,displays) is not null then
                update private.personality_staged_previews
                   set activated_import_id=p_import_id,activated_revision=rev
                 where user_id=p_owner and sources=entry.sources and packet=entry.packet;
                active := active+1;
            end if;
        exception when others then
            raise log 'Staged preview group unavailable (%)',sqlstate;
        end;
    end loop;
    return active;
end;
$$;
revoke all on function private.activate_personality_previews(uuid,uuid) from public,anon,authenticated;

-- The app inserts the report before creating/updating its connection. Run at
-- commit so both are visible, even if the full analysis job waits for photos.
-- No raw report text is read here. A rejected group cannot block the saved
-- report or the worker's independent ordinary delivery path.
create or replace function private.activate_staged_personality_previews()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
    perform private.activate_personality_previews(new.user_id,(new.extra->>'import_id')::uuid);
    return null;
exception when others then
    raise log 'Staged preview unavailable (%)',sqlstate;
    return null;
end;
$$;
revoke all on function private.activate_staged_personality_previews() from public,anon,authenticated;
drop trigger if exists activate_staged_personality_previews on public.distilled_records;
create constraint trigger activate_staged_personality_previews
    after insert or update on public.distilled_records
    deferrable initially deferred for each row
    when (new.source='chatgpt' and new.data_type='personality_v4'
          and new.item_id='current' and new.removed_at is null)
    execute function private.activate_staged_personality_previews();
commit;
