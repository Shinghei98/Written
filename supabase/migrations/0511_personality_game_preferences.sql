-- A game can have two independent answers. The v2 selector can ask about
-- liking a known game directly. When play is unresolved it must put that
-- game's play question first and require a Yes. A reviewed artist can also
-- stand alone if the worker found no applicable genre. Preserve v1 decks,
-- question tokens and prior responses. No data rewrite or phone API change.
begin;
set local lock_timeout = '3s';

create or replace function private.replace_personality_questions(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_digest text
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    version text := p_cards#>>'{0,policy_version}';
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
         where version is null or version not in ('written-card-policy-v1','written-card-policy-v2')
            or c->>'policy_version' is distinct from version
            or (version='written-card-policy-v2' and proof->>'selection' is distinct from version)
            or jsonb_typeof(c->'concept_key') is distinct from 'string'
            or proof->'concept_key' is distinct from c->'concept_key'
            or proof->'skip_if_yes' is distinct from coalesce(c->'skip_if_yes','[]')
            or not (proof ? 'stage')
            or proof->'policy' is distinct from (
                select jsonb_object_agg(k,v) from jsonb_each(c) fields(k,v)
                 where k in ('policy_version','category','artist_type','requires_yes',
                             'requires_any_yes','inherit_ids','auto_verify_ids')
            )
            or (case
                when kind='city' then intent='place_visit'
                when kind='activity' then intent='activity_experience'
                    or (intent='activity_preference' and c ? 'requires_yes')
                when kind='occasion' then intent='activity_experience'
                when kind in ('genre','cuisine','topic') then intent='concept_preference'
                when kind in ('artist','creator') then intent='person_preference'
                when kind='screen' then intent='screen_experience'
                when kind='game' and version='written-card-policy-v2' then
                    coalesce(c->'skip_if_yes','[]')='[]' and (
                        (intent='game_experience' and not (c ? 'requires_yes')
                         and c->>'question' ~ '^Have you ever played [^?]+[?]$')
                        or (intent='game_preference' and c->>'question' ~ '^Do you like [^?]+[?]$'
                            and (not (proof ? 'ontology') or proof#>>'{ontology,decision}' =
                                 case when c ? 'requires_yes' then 'conditional' else 'ready' end)))
                when kind='game' then intent='game_experience'
                when kind='book' then intent='book_experience'
            end) is not true
            or (kind='artist' and (not (c ? 'artist_type') or
                (version='written-card-policy-v1' and not (c ?| array['requires_yes','requires_any_yes']))))
            or (c ? 'artist_type' and (kind<>'artist' or c->'artist_type' not in ('"group"','"solo"')))
            or (c ? 'requires_yes' and jsonb_typeof(c->'requires_yes')<>'string')
            or (c ? 'requires_any_yes' and (kind<>'artist' or c ? 'requires_yes' or c->'requires_any_yes'='[]'))
            or (c ? 'inherit_ids' and kind not in ('city','cuisine'))
            or (c ? 'auto_verify_ids' and (kind<>'artist' or c->>'artist_type' is distinct from 'group'))
            or exists (
                select from unnest(array['skip_if_yes','requires_any_yes','inherit_ids','auto_verify_ids']) k
                 where c ? k and jsonb_typeof(c->k)<>'array'
            )
    ) then return false; end if;

    -- Every parent, even an already answered one, is projected before
    -- its children. No missing parent, cycle, duplicate or contradictory
    -- edge. A genre can open an artist. Only participation opens enjoyment.
    if exists (
        with incoming as materialized (
            select c->>'id' as id, c->>'category' as kind, c#>>'{provenance,intent}' as intent, ord, c
              from jsonb_array_elements(p_cards) with ordinality a(c,ord)
        ), links as (
            select child.*, g.parent, g.positive, count(*) over(partition by child.id,g.parent) as occurrences
              from incoming child
              cross join lateral (
                  select child.c->>'requires_yes' as parent,true as positive where child.c ? 'requires_yes'
                  union all select jsonb_array_elements_text(child.c->'requires_any_yes'),true
                  union all select jsonb_array_elements_text(child.c->'skip_if_yes'),false
              ) g
        )
        select 1 from links l left join incoming p on p.id=l.parent
         where p.ord is null or p.ord>=l.ord or l.occurrences>1
            or (l.positive and l.kind='artist' and p.kind<>'genre')
            or (l.positive and l.intent='activity_preference'
                and (p.kind<>'activity' or p.intent<>'activity_experience'))
        union all
        -- The selector emits both wordings from the same reviewed title.
        -- When play is in this deck the preference cannot bypass it. When
        -- play is absent the preference cannot name a different parent.
        select 1 from incoming pref left join incoming play
          on play.intent='game_experience'
         and lower(play.c->>'question')=lower('Have you ever played ' ||
             substr(pref.c->>'question',length('Do you like ')+1))
         where pref.intent='game_preference'
           and (pref.c->>'requires_yes' is distinct from play.id
                or pref.c->>'concept_key'=play.c->>'concept_key')
    ) or exists (
        -- An inherited detail has one parent. Multiple groups can name
        -- the same member, but only once each.
        select from jsonb_array_elements(p_cards) with ordinality a(c,ord)
         cross join lateral jsonb_array_elements_text(coalesce(c->'inherit_ids',c->'auto_verify_ids')) d(id)
         group by d.id having d.id is null or d.id !~ '^K[0-9a-f]{32}$'
            or count(*)>count(distinct ord) or (bool_or(c ? 'inherit_ids') and count(*)>1)
    ) then return false; end if;

    if not private.store_personality_questions_0508(p_owner,p_import_id,p_revision,p_cards,p_digest)
    then return false; end if;
    delete from private.personality_preview_refreshes where user_id=p_owner;
    -- The connection lock is still held. Never update an answered row,
    -- including its original ordinal, receipt, or card token.
    delete from private.personality_card_policies where user_id=p_owner;
    insert into private.personality_card_policies
        (user_id,question_id,revision,prediction_sha256,ordinal,policy,skip_if_yes)
    select p_owner,c->>'id',p_revision,p_digest,ord::integer,c#>'{provenance,policy}',
           array(select jsonb_array_elements_text(c->'skip_if_yes'))
      from jsonb_array_elements(p_cards) with ordinality a(c,ord);
    return true;
end;
$$;
revoke all on function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
    from public,anon,authenticated;

-- One ordered walk, as in tools/conditional_questions.py. A historical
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
                   min(h.question) filter (where not h.hidden) as wording
              from private.personality_effective_responses(p_owner) h where h.recency=1 group by 1
        ), deferred as (
            select distinct coalesce(a.concept_key,d.question_id) as key
              from private.personality_question_deferrals d
              left join private.personality_concept_aliases a on (a.user_id,a.question_id)=(d.user_id,d.question_id)
             where d.user_id=p_owner and d.import_id=p_import_id
        )
        select p.*,q.card_id,q.question,coalesce(a.concept_key,q.concept_key,q.question_id) as key,
               h.confirmed,h.wording,q.answer is null and q.neutral_at is null and d.key is null as pending
          from private.personality_card_policies p
          join private.personality_questions q on (q.user_id,q.question_id)=(p.user_id,p.question_id)
          left join private.personality_concept_aliases a on (a.user_id,a.question_id)=(q.user_id,q.question_id)
          left join latest h on h.key=coalesce(a.concept_key,q.concept_key,q.question_id)
          left join deferred d on d.key=coalesce(a.concept_key,q.concept_key,q.question_id)
         where p.user_id=p_owner and q.import_id=p_import_id
           and p.policy->>'policy_version' in ('written-card-policy-v1','written-card-policy-v2')
           and (q.answer is not null or q.neutral_at is not null or
                (q.revision=p.revision and q.prediction_sha256 is not distinct from p.prediction_sha256
                 and q.provenance->'policy'=p.policy and q.skip_if_yes=p.skip_if_yes))
         order by p.ordinal
    loop
        reachable := not (r.skip_if_yes && reached_yes)
            and case when r.policy ? 'requires_yes' then r.policy->>'requires_yes'=any(reached_yes)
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
        skip_if_yes := r.skip_if_yes;
        policy := r.policy;
        show_card := reachable and r.pending and r.confirmed is null;
        yes_question := case when reachable and r.confirmed then r.wording end;
        return next;
    end loop;
end;
$$;
revoke all on function private.personality_policy_cards(uuid,uuid) from public,anon,authenticated;

commit;
