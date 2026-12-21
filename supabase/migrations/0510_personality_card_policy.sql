-- Early cards, final cards and an operator refresh must pass the same
-- gate. Keep the current ordered graph separate from what was actually
-- answered. A preview may have been answered before we knew its links,
-- and editing that answer must immediately affect the new graph. No
-- backfill of unclassified pending cards: publish them through v1 first.
begin;
set local lock_timeout = '3s';

create table if not exists private.personality_card_policies (
    user_id uuid not null,
    question_id text not null,
    revision text not null,
    prediction_sha256 text,
    ordinal integer not null,
    policy jsonb not null,
    skip_if_yes text[] not null,
    primary key (user_id,question_id),
    unique (user_id,ordinal),
    foreign key (user_id,question_id) references private.personality_questions(user_id,question_id)
        on delete cascade
);
alter table private.personality_card_policies enable row level security;
revoke all on private.personality_card_policies from public,anon,authenticated;

-- A reviewed empty deck is a result too. Keep one marker until a source
-- changes, the Personality connection is removed or a job takes over.
create table if not exists private.personality_preview_refreshes (
    user_id uuid primary key,
    source text not null default 'chatgpt' check(source='chatgpt'),
    import_id uuid not null,
    input_revision text not null,
    policy_version text not null,
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade
);
alter table private.personality_preview_refreshes enable row level security;
revoke all on private.personality_preview_refreshes from public,anon,authenticated;

-- Keep 0508's receipt, source, scope, lock and retry checks verbatim.
-- The internal helper alone cannot enable delivery: every pending row
-- also needs the matching policy projection made below. Reapplying this
-- migration must never rename a wrapper to its own implementation.
do $$
begin
    if to_regprocedure('private.store_personality_questions_0508(uuid,uuid,text,jsonb,text)') is null then
        alter function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
            rename to store_personality_questions_0508;
    end if;
    if to_regprocedure('private.personality_review_items_0509(uuid,uuid,text,text,text)') is null then
        alter function private.personality_review_items(uuid,uuid,text,text,text)
            rename to personality_review_items_0509;
    end if;
end;
$$;
revoke all on function private.store_personality_questions_0508(uuid,uuid,text,jsonb,text),
    private.personality_review_items_0509(uuid,uuid,text,text,text) from public,anon,authenticated;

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
         where c->>'policy_version' is distinct from 'written-card-policy-v1'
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
                when kind='game' then intent='game_experience'
                when kind='book' then intent='book_experience'
            end) is not true
            or (kind='artist' and not (c ? 'artist_type' and c ?| array['requires_yes','requires_any_yes']))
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
        select from links l left join incoming p on p.id=l.parent
         where p.ord is null or p.ord>=l.ord or l.occurrences>1
            or (l.positive and l.kind='artist' and p.kind<>'genre')
            or (l.positive and l.intent='activity_preference'
                and (p.kind<>'activity' or p.intent<>'activity_experience'))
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
           and p.policy->>'policy_version'='written-card-policy-v1'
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

-- 0507's read and both answer RPCs call this function. Nothing new on
-- the wire. Only send skip tokens for earlier, visible cards in this batch.
create or replace function private.visible_personality_questions(p_owner uuid,p_import_id uuid)
returns table (card_id text,question text,ordinal integer,parents text[],
               revision text,prediction_sha256 text)
language sql stable security invoker set search_path = '' as $$
    with cards as materialized (
        select * from private.personality_policy_cards(p_owner,p_import_id)
    ), visible as materialized (
        select distinct on (c.concept) c.* from cards c
         where c.show_card order by c.concept,c.ordinal,c.card_id
    )
    select v.card_id,v.question,v.ordinal,
           array(
               select p.card_id
                 from unnest(v.skip_if_yes) with ordinality l(id,ord)
                 join cards original on original.question_id=l.id
                 join visible p on p.concept=original.concept
                where p.ordinal<v.ordinal and p.revision=v.revision
                  and p.prediction_sha256 is not distinct from v.prediction_sha256
                group by p.card_id order by min(l.ord)
           ),v.revision,v.prediction_sha256
      from visible v
$$;
revoke all on function private.visible_personality_questions(uuid,uuid) from public,anon,authenticated;

-- Derive display details only against this exact sealed report. Neither
-- a detail nor its inferred status ever becomes a swipe, a learning vote,
-- or permission to open another gate. Keep the answer field exclusively
-- for the person's own response. Edits beat links. Bind the review token
-- to the explanation so another device cannot edit a stale projection.
create or replace function private.personality_review_items(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_preview text
) returns table (claim_id text,kind text,label text,reason text,confidence text,
                 original_import_id uuid,revision text,prediction_sha256 text,receipt text,
                 model text,evidence_ids text[],answer text,correction text,hidden boolean,
                 edited boolean,evidence_count integer,ordinal bigint,token text,link_status text)
language sql stable security invoker set search_path = '' as $$
    with links as (
        select distinct on (d.id) d.id,c.question_id,c.yes_question,
               case when c.policy ? 'auto_verify_ids' then 'automatically_verified' else 'inherited' end as status
          from private.personality_policy_cards(p_owner,p_import_id) c
          cross join lateral jsonb_array_elements_text(coalesce(c.policy->'inherit_ids',c.policy->'auto_verify_ids')) d(id)
         where c.revision=p_revision and c.prediction_sha256=p_digest and c.yes_question is not null
         order by d.id,c.ordinal
    )
    select i.claim_id,i.kind,i.label,
           case l.status
               when 'automatically_verified' then
                   'Automatically verified through the group. You answered Yes to “'||l.yes_question||'” '
               when 'inherited' then
                   'Possible detail linked to your Yes to “'||l.yes_question||'” This detail is unconfirmed. '
               else '' end || i.reason,
           case l.status when 'automatically_verified' then 'Automatically verified'
                         when 'inherited' then 'tentative' else i.confidence end,
           i.original_import_id,i.revision,i.prediction_sha256,i.receipt,i.model,i.evidence_ids,
           i.answer,i.correction,i.hidden,i.edited,i.evidence_count,i.ordinal,
           case when l.status is null then i.token else encode(sha256(convert_to(jsonb_build_array(
               i.token,l.status,l.question_id,l.yes_question)::text,'UTF8')),'hex') end,
           l.status
      from private.personality_review_items_0509(p_owner,p_import_id,p_revision,p_digest,p_preview) i
      left join links l on l.id=i.claim_id and i.answer is null and i.correction is null and not i.hidden
                       and (l.status='inherited' or (i.kind='interest' and i.confidence='supported'))
$$;
revoke all on function private.personality_review_items(uuid,uuid,text,text,text)
    from public,anon,authenticated;

create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
        'items',coalesce((
            select jsonb_agg(jsonb_build_object(
                'id',i.claim_id,'kind',i.kind,'label',i.label,'reason',i.reason,'confidence',i.confidence,
                'receipt',i.token,'answer',i.answer,'correction',i.correction,'hidden',i.hidden,
                'added',left(i.claim_id,1)='U','question',left(i.claim_id,1)='Q',
                'edited',i.edited,'evidence_count',i.evidence_count,'link_status',i.link_status
            ) order by i.ordinal,i.claim_id)
              from private.personality_review_items(auth.uid(),p_import_id,s.input_revision,s.fingerprint,s.preview) i
        ),'[]'::jsonb))
      from private.personality_review_scope(auth.uid(),p_import_id) s
      left join private.personality_claim_reports r
        on (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
           (auth.uid(),p_import_id,s.input_revision,s.fingerprint)
$$;
revoke all on function api.personality_claim_review(uuid) from public,anon;
grant execute on function api.personality_claim_review(uuid) to authenticated;

notify pgrst,'reload schema';
commit;
