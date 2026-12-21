-- One current selection policy for staged, live and sealed cards. Keep the
-- immutable tap history independent of the current projection. In particular,
-- an old Yes can unlock a newly reviewed child without reviving an old card.
begin;
set local lock_timeout = '3s';

create or replace function private.personality_card_selection()
returns text language sql stable security invoker set search_path = '' as $$
    select 'written-cards-8'::text
$$;
revoke all on function private.personality_card_selection() from public,anon,authenticated;

-- A wire format is not a selection version. Missing and old receipts remain
-- readable as history but cannot be published, rebound or replayed as new.
create or replace function private.current_personality_card(c jsonb)
returns boolean language sql stable security invoker set search_path = '' as $$
    select coalesce(
        c->>'policy_version'='written-card-policy-v2'
        and c#>>'{provenance,selection}'=c->>'policy_version'
        and c#>>'{provenance,ontology,selection_version}'=private.personality_card_selection()
        and coalesce(c->'skip_if_yes','[]')='[]'
        and c#>'{provenance,skip_if_yes}'='[]'
        and not (c ?| array['inherit_ids','auto_verify_ids','topic_pair'])
        and not ((c->'provenance') ?| array['topic_pair','pair_snapshot'])
        and c#>>'{provenance,ontology,comparison_only}' is distinct from 'true'
        and not ((c#>'{provenance,policy}') ?| array['inherit_ids','auto_verify_ids'])
        and (c#>>'{provenance,ontology,decision}' is distinct from 'conditional'
             or c ?| array['requires_yes','requires_any_yes'])
        and (c#>>'{provenance,intent}' not in ('activity_preference','game_preference')
             or c ? 'requires_yes'),false)
$$;
revoke all on function private.current_personality_card(jsonb) from public,anon,authenticated;

-- Existing projections have no release stamp and are therefore inactive.
-- Scope the stamp to the published graph, not the older receipt on a tap.
alter table private.personality_card_policies add column if not exists selection_version text;
alter table private.personality_staged_previews add column if not exists selection_version text;

-- Previous wording-only aliases could conflate interest in a subject
-- with enjoyment of doing it. Move only explicit activity-preference keys.
-- Never rewrite a historical receipt, a swipe or an operator-corrected alias.
with typed as (
    select user_id,question_id,concept_key from private.personality_response_history
     where provenance->>'intent'='activity_preference'
       and coalesce(provenance#>>'{ontology,selection_version}','') ~ '^(written-cards-[1-7])?$'
    union
    select user_id,question_id,concept_key from private.personality_questions
     where provenance->>'intent'='activity_preference'
       and coalesce(provenance#>>'{ontology,selection_version}','') ~ '^(written-cards-[1-7])?$'
)
update private.personality_concept_aliases a
   set concept_key='C'||left(encode(sha256(convert_to('activity_preference'||chr(31)||t.concept_key,'UTF8')),'hex'),32)
  from typed t
 where (a.user_id,a.question_id,a.concept_key)=(t.user_id,t.question_id,t.concept_key);

create or replace function private.replace_personality_questions(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_digest text
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    if jsonb_typeof(p_cards) is distinct from 'array' then return false; end if;
    if exists (select from jsonb_array_elements(p_cards) a(c) where jsonb_typeof(c)<>'object')
       or exists (select from jsonb_array_elements(p_cards) a(c) group by c->>'id' having count(*)>1)
    then return false; end if;

    -- Both the graph and its worker receipt describe the same
    -- category, links and exceptions. Validate even unreachable branches.
    if exists (
        select from jsonb_array_elements(p_cards) a(c)
        cross join lateral (values(c->>'category',c->'provenance',c#>>'{provenance,intent}')) x(kind,proof,intent)
         where not private.current_personality_card(c)
            or jsonb_typeof(c->'concept_key') is distinct from 'string'
            or proof->'concept_key' is distinct from c->'concept_key'
            or proof->'skip_if_yes' is distinct from coalesce(c->'skip_if_yes','[]')
            or not (proof ? 'stage')
            or proof->'policy' is distinct from (
                select jsonb_object_agg(k,v) from jsonb_each(c) fields(k,v)
                 where k in ('policy_version','category','artist_type','requires_yes',
                             'requires_any_yes')
            )
            or (case
                when kind='city' then intent='place_visit'
                when kind='activity' then intent='activity_experience'
                    or (intent='activity_preference' and c ? 'requires_yes')
                when kind='occasion' then intent='activity_experience'
                when kind in ('genre','cuisine','topic') then intent='concept_preference'
                when kind in ('artist','creator') then intent='person_preference'
                when kind='screen' then intent='screen_experience'
                when kind='game' then
                    (intent='game_experience' and not (c ? 'requires_yes')
                      and c->>'question' ~ '^Have you ever played [^?]+[?]$')
                    or (intent='game_preference' and c->>'question' ~ '^Do you like [^?]+[?]$'
                      and proof#>>'{ontology,decision}'='conditional')
                when kind='book' then intent='book_experience'
            end) is not true
            or (kind='artist' and not (c ? 'artist_type'))
            or (c ? 'artist_type' and (kind<>'artist' or c->'artist_type' not in ('"group"','"solo"')))
            or (c ? 'requires_yes' and jsonb_typeof(c->'requires_yes')<>'string')
            or (c ? 'requires_any_yes' and (kind<>'artist' or c ? 'requires_yes' or c->'requires_any_yes'='[]'))
            or (c ? 'requires_any_yes' and jsonb_typeof(c->'requires_any_yes')<>'array')
    ) then return false; end if;

    -- Every parent, even an already answered one, is projected before
    -- its children. No missing parent, cycle, duplicate or contradictory
    -- edge. A genre can open an artist. Only participation opens enjoyment.
    if exists (
        with incoming as materialized (
            select c->>'id' as id, c->>'category' as kind, c#>>'{provenance,intent}' as intent, ord, c
              from jsonb_array_elements(p_cards) with ordinality a(c,ord)
        ), links as (
            select child.*, g.parent, count(*) over(partition by child.id,g.parent) as occurrences
              from incoming child
              cross join lateral (
                  select child.c->>'requires_yes' as parent where child.c ? 'requires_yes'
                  union all select jsonb_array_elements_text(child.c->'requires_any_yes')
              ) g
        )
        select 1 from links l left join incoming p on p.id=l.parent
         where p.ord is null or p.ord>=l.ord or l.occurrences>1
            or (l.kind='artist' and p.kind<>'genre')
            or (l.intent in ('activity_preference','game_preference')
                and (p.intent<>l.kind||'_experience'
                     or p.c->>'concept_key'=l.c->>'concept_key'
                     or regexp_replace(lower(p.c->>'question'),'^have you (ever )?(tried|played) ','')
                        <>regexp_replace(lower(l.c->>'question'),'^do you (like|enjoy) ','')))
    ) then return false; end if;

    if not private.store_personality_questions_0508(p_owner,p_import_id,p_revision,p_cards,p_digest)
    then return false; end if;
    -- A retired, unanswered spelling may have only an old alias left.
    update private.personality_concept_aliases a set concept_key=c->>'concept_key'
      from jsonb_array_elements(p_cards) item(c)
     where a.user_id=p_owner and a.question_id=c->>'id'
       and c#>>'{provenance,intent}'='activity_preference'
       and a.concept_key<>c->>'concept_key'
       and not exists (select from private.personality_response_history h
                        where h.user_id=a.user_id and h.question_id=a.question_id);
    delete from private.personality_preview_refreshes where user_id=p_owner;
    -- The connection lock is still held. Never update an answered row,
    -- including its original ordinal, receipt, or card token.
    delete from private.personality_card_policies where user_id=p_owner;
    insert into private.personality_card_policies
        (user_id,question_id,revision,prediction_sha256,ordinal,policy,skip_if_yes,selection_version,preview_override)
    select p_owner,c->>'id',p_revision,p_digest,ord::integer,c#>'{provenance,policy}',
           '{}'::text[],private.personality_card_selection(),
           case when p_digest is null and (q.answer is not null or q.neutral_at is not null)
                     and q.provenance is distinct from c->'provenance' then c end
      from jsonb_array_elements(p_cards) with ordinality a(c,ord)
      join private.personality_questions q on q.user_id=p_owner and q.question_id=c->>'id';
    return true;
end;
$$;
revoke all on function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
    from public,anon,authenticated;

-- One ordered walk, with positive prerequisites only. A historical
-- child Yes can only open a descendant while the child itself is reachable.
-- Resolve aliases and edits at read time. A conflicting tie never counts
-- as Yes. Hidden answers still govern delivery but aren't shown as reasons.
create or replace function private.personality_policy_cards(p_owner uuid,p_import_id uuid)
returns table (question_id text,card_id text,question text,concept text,ordinal integer,
               revision text,prediction_sha256 text,skip_if_yes text[],policy jsonb,
               show_card boolean,yes_question text)
language plpgsql stable security invoker set search_path = '' as $$
declare
    r record;
    reached_yes text[] := '{}';
    reachable boolean;
begin
    for r in
        with latest as (
            select coalesce(h.concept_key,h.question_id) as key,bool_and(h.response='yes') as confirmed,
                   max(h.answered_at) as answered_at, min(h.question) filter (where not h.hidden) as wording
              from private.personality_effective_responses(p_owner) h where h.recency=1 group by 1
        ), deferred as (
            select distinct coalesce(a.concept_key,d.question_id) as key
              from private.personality_question_deferrals d
              left join private.personality_concept_aliases a on (a.user_id,a.question_id)=(d.user_id,d.question_id)
             where d.user_id=p_owner and d.import_id=p_import_id
        )
        select p.*,q.card_id,q.question,coalesce(a.concept_key,q.concept_key,q.question_id) as key,
               case when e.edited_at is not null and (h.answered_at is null or e.edited_at>h.answered_at)
                    then e.operation='yes' else h.confirmed end as confirmed,
               h.wording,q.answer is null and q.neutral_at is null and d.key is null as pending
          from private.personality_card_policies p
          join private.personality_questions q on (q.user_id,q.question_id)=(p.user_id,p.question_id)
          left join private.personality_concept_aliases a on (a.user_id,a.question_id)=(q.user_id,q.question_id)
          left join latest h on h.key=coalesce(a.concept_key,q.concept_key,q.question_id)
          -- Only a direct edit of this exact typed claim can stand in
          -- for a tap. Hide, restore and additions never supply answers.
          left join private.personality_latest_claim_edits(p_owner) e
            on e.question_id is null and e.operation in ('yes','no','neutral','correct')
           and e.claim_id='K'||left(coalesce(p.preview_override->'provenance',q.provenance)
                                    #>>'{ontology,proposition}',32)
          left join deferred d on d.key=coalesce(a.concept_key,q.concept_key,q.question_id)
         where p.user_id=p_owner and q.import_id=p_import_id
           and p.selection_version=private.personality_card_selection()
           and (q.answer is not null or q.neutral_at is not null or
                (q.revision=p.revision and q.prediction_sha256 is not distinct from p.prediction_sha256
                 and q.provenance->'policy'=p.policy))
         order by p.ordinal
    loop
        reachable := case when r.policy ? 'requires_yes' then r.policy->>'requires_yes'=any(reached_yes)
                     when r.policy ? 'requires_any_yes' then r.policy->'requires_any_yes' ?| reached_yes
                     else true end;
        if reachable and r.confirmed then
            reached_yes := array_append(reached_yes,r.question_id);
        end if;
        question_id := r.question_id;
        card_id := r.card_id;
        question := r.question;
        concept := r.key;
        ordinal := r.ordinal;
        revision := r.revision;
        prediction_sha256 := r.prediction_sha256;
        skip_if_yes := '{}';
        policy := r.policy;
        show_card := reachable and r.pending and r.confirmed is null;
        yes_question := case when reachable and r.confirmed then r.wording end;
        return next;
    end loop;
end;
$$;
revoke all on function private.personality_policy_cards(uuid,uuid) from public,anon,authenticated;

-- Return only playable cards. Older clients expect an empty parent array.
create or replace function private.visible_personality_questions(p_owner uuid,p_import_id uuid)
returns table (card_id text,question text,ordinal integer,parents text[],
               revision text,prediction_sha256 text)
language sql stable security invoker set search_path = '' as $$
    select distinct on (c.concept) c.card_id,c.question,c.ordinal,'{}'::text[],c.revision,c.prediction_sha256
      from private.personality_policy_cards(p_owner,p_import_id) c
     where c.show_card order by c.concept,c.ordinal,c.card_id
$$;
revoke all on function private.visible_personality_questions(uuid,uuid) from public,anon,authenticated;

-- NULL rejects a stale or invalid publication. Zero is a valid, currently
-- exhausted deck. The count is after aliases, deferrals, and all parent gates.
create or replace function private.merge_personality_preview(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_items jsonb, p_scope text[]
) returns integer language plpgsql security invoker set search_path = '' as $$
declare
    previous jsonb;
    merged jsonb;
    displays jsonb;
    playable integer;
begin
    if jsonb_typeof(p_cards) is distinct from 'array'
       or jsonb_typeof(p_items) is distinct from 'array' then return null; end if;
    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found or not exists (
        select from private.personality_question_scope(p_owner,p_import_id,p_revision) s
         where s.preview=p_revision and s.fingerprint is null
    ) or exists (
        select from private.personality_preview_refreshes r
         where r.user_id=p_owner and r.import_id=p_import_id
           and r.policy_version=private.personality_card_selection()
           and r.input_revision=private.personality_revision(p_owner)
           and not exists (select from private.personality_jobs j where j.user_id=r.user_id)
    ) then return null; end if;

    -- Require one matching evidence payload per card, including unchanged
    -- retries. Never let an old evidence row fill a gap in a new submission.
    if jsonb_array_length(p_cards)<>jsonb_array_length(p_items)
       or exists (select from jsonb_array_elements(p_cards) a(c)
                   group by c->>'id' having count(*)<>1)
       or exists (select from jsonb_array_elements(p_items) a(i)
                   group by i->>'receipt' having count(*)<>1)
       or exists (
        select from jsonb_array_elements(p_cards) a(c)
          left join jsonb_array_elements(p_items) b(i) on i->>'receipt'=c#>>'{provenance,receipt}'
          left join private.personality_question_evidence e
            on (e.user_id,e.import_id,e.question_id,e.receipt)=
               (p_owner,p_import_id,c->>'id',i->>'receipt')
         where i is null or not private.current_personality_card(c)
            or (c->'provenance' @> jsonb_build_object('owner',p_owner,'import_id',p_import_id,
                 'revision',p_revision,'stage','preview','question_id',c->>'id',
                 'concept_key',c->>'concept_key','skip_if_yes',coalesce(c->'skip_if_yes','[]'))) is not true
            or jsonb_typeof(c->'sources') is distinct from 'array'
            or c->'sources' is distinct from c#>'{provenance,dependencies}'
            or to_jsonb(private.personality_evidence_ids(i->'evidence'))
                  is distinct from c#>'{provenance,evidence_ids}'
            or (e.receipt is not null and e.evidence is distinct from i->'evidence')
    ) then return null; end if;

    -- Rebuild exactly the active projection, never rows from an old import,
    -- a different revision, or a sealed result. Keep answered ancestors.
    select coalesce(jsonb_agg(coalesce(p.preview_override,
               p.policy||jsonb_build_object('id',q.question_id,'question',q.question,
                    'concept_key',q.concept_key,'sources',q.provenance->'dependencies',
                    'skip_if_yes',p.skip_if_yes,'provenance',q.provenance))
               order by p.ordinal),'[]')
      into previous
      from private.personality_card_policies p
      join private.personality_questions q using(user_id,question_id)
     where p.user_id=p_owner and q.import_id=p_import_id and p.revision=p_revision
       and p.prediction_sha256 is null and p.selection_version=private.personality_card_selection();

    -- Keep existing positions and tokens on append. If a refreshed group
    -- changes an existing card's edges, put its complete ordered graph first
    -- so both its new parents and any retained children stay in order.
    with old as (
        select c->>'id' as id,c,ord from jsonb_array_elements(previous) with ordinality a(c,ord)
    ), incoming as (
        select c->>'id' as id,c||jsonb_build_object('skip_if_yes',coalesce(c->'skip_if_yes','[]')) as c,ord
          from jsonb_array_elements(p_cards) with ordinality a(c,ord)
    ), combined as (
        select o.ord as prior,n.ord as fresh,o.c as original,
            case
            -- Keep the original, fully attributable receipt if another
            -- packet merely reordered the same content-addressed witnesses.
            when o.c-array['provenance','sources']=n.c-array['provenance','sources']
             and o.c#>'{provenance,evidence_ids}' @> (n.c#>'{provenance,evidence_ids}')
             and n.c#>'{provenance,evidence_ids}' @> (o.c#>'{provenance,evidence_ids}')
             and (o.c#>'{provenance,policy}',o.c#>'{provenance,intent}',o.c#>'{provenance,model}',
                  o.c#>'{provenance,implementation}',o.c#>'{provenance,ontology,weights_sha256}')
                 is not distinct from
                 (n.c#>'{provenance,policy}',n.c#>'{provenance,intent}',n.c#>'{provenance,model}',
                  n.c#>'{provenance,implementation}',n.c#>'{provenance,ontology,weights_sha256}')
            then o.c
            else coalesce(n.c,o.c) end as c
        from old o full join incoming n using(id)
        -- A complete reviewed snapshot withdraws obsolete cards for exactly
        -- its sources. A delta (null scope) leaves other claims alone.
        where n.id is not null or p_scope is null
           or (o.c->'sources' <@ to_jsonb(p_scope)) is not true
    ), reorder as (
        select exists (select from combined where prior is not null and
                      (original->'skip_if_yes' is distinct from c->'skip_if_yes'
                       or original#>'{provenance,policy}' is distinct from c#>'{provenance,policy}')) as needed
    )
    select coalesce(jsonb_agg(c order by case when needed then fresh else prior end nulls last,
                                         prior,fresh),'[]')
      into merged from combined cross join reorder;

    if merged<>previous then
        -- 0508 changes a pending row only if its fields differ. An identical
        -- retry skips all writes, including the Realtime wakeup.
        if not private.replace_personality_questions(p_owner,p_import_id,p_revision,merged,null)
        then return null; end if;

        select p_items||coalesce(jsonb_agg(jsonb_build_object('receipt',e.receipt,'evidence',e.evidence)),'[]')
          into displays
          from private.personality_questions q
          join private.personality_question_evidence e using(user_id,import_id,question_id)
         where q.user_id=p_owner and q.import_id=p_import_id and q.answer is null and q.neutral_at is null
           and e.receipt=q.provenance->>'receipt'
           and not exists (select from jsonb_array_elements(p_items) a(i) where i->>'receipt'=e.receipt);
        if not private.publish_personality_question_evidence(p_owner,p_import_id,displays)
        then raise exception 'Preview evidence changed' using errcode='P0513'; end if;
    end if;

    select count(*) into playable from private.visible_personality_questions(p_owner,p_import_id)
     where revision=p_revision and prediction_sha256 is null;
    return playable;
exception when sqlstate 'P0513' then
    -- Roll back the complete publication even if a caller commits a rejection.
    return null;
end;
$$;
revoke all on function private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb,text[])
    from public,anon,authenticated;

-- Independent staged packets are deltas, never negative evidence.
create or replace function private.merge_personality_preview(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_items jsonb
) returns integer language sql security invoker set search_path = '' as $$
    select private.merge_personality_preview(p_owner,p_import_id,p_revision,p_cards,p_items,null::text[])
$$;
revoke all on function private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb)
    from public,anon,authenticated;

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
                or not private.current_personality_card(c)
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
     where user_id=p_owner and (expires_at<=now() or (sources=p_sources and (version<>p_version or (packet=p_packet and p_packet='primary' and p_cards='[]'))));
    if p_cards<>'[]' or p_packet<>'primary' then
        insert into private.personality_staged_previews as old_group(user_id,sources,packet,version,cards,items,expires_at,selection_version)
        values(p_owner,p_sources,p_packet,p_version,p_cards,p_items,now()+interval '24 hours',private.personality_card_selection())
        on conflict(user_id,sources,packet) do update
           set selection_version=excluded.selection_version,version=excluded.version,cards=excluded.cards,items=excluded.items,expires_at=excluded.expires_at,
               activated_import_id=case when (old_group.selection_version,old_group.cards,old_group.items)=(excluded.selection_version,excluded.cards,excluded.items)
                                        then old_group.activated_import_id end,
               activated_revision=case when (old_group.selection_version,old_group.cards,old_group.items)=(excluded.selection_version,excluded.cards,excluded.items)
                                       then old_group.activated_revision end;
    end if;
    return true;
end;
$$;
revoke all on function private.stage_personality_preview(uuid,text[],text,jsonb,jsonb,text)
    from public,anon,authenticated;

create or replace function private.activate_personality_previews(p_owner uuid,p_import_id uuid)
returns integer language plpgsql security invoker set search_path = '' as $$
declare
    entry record;
    rev text;
    delivery jsonb;
    displays jsonb;
    active integer := 0;
    changed_sources text[] := '{}';
begin
    if p_import_id is null or not exists(
        select from private.personality_staged_previews where user_id=p_owner
          and selection_version=private.personality_card_selection()
    ) then return 0; end if;
    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found then return 0; end if;
    rev := private.personality_preview_revision(p_owner);
    if not exists (select from private.personality_question_scope(p_owner,p_import_id,rev)
                    where preview=rev and fingerprint is null) then return 0; end if;
    for entry in select * from private.personality_staged_previews where user_id=p_owner
          and selection_version=private.personality_card_selection()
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
            -- A late source delta must not override an already completed
            -- review of the same sources. Replay only affected aggregates.
            if entry.activated_import_id=p_import_id and entry.activated_revision=rev
               and (entry.packet='primary' or not (entry.sources && changed_sources)) then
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
            if private.merge_personality_preview(p_owner,p_import_id,rev,
                    coalesce(delivery,'[]'),coalesce(displays,'[]'),
                    case when entry.packet<>'primary' then entry.sources end) is not null then
                changed_sources := changed_sources || entry.sources;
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

commit;
