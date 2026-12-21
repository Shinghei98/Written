-- The committed policy graph is the only publication index. It includes
-- gated children and the current projection of answered parents. A missing
-- display on a pending card forces repair of just that card.
begin;
set local lock_timeout = '3s';

create or replace function private.personality_preview_versions(p_owner uuid,p_import_id uuid)
returns table(question_id text,receipt text,revision text,dependencies jsonb,
              inventory_sources jsonb,reusable boolean,slot integer)
language sql stable security invoker set search_path='' as $$
    select p.question_id,v.proof->>'receipt',p.revision,v.proof->'dependencies',
           v.proof->'inventory_sources',e.receipt is not null,p.ordinal
      from private.personality_card_policies p
      join private.personality_questions q using(user_id,question_id)
      cross join lateral (values(coalesce(p.preview_override->'provenance',q.provenance))) v(proof)
      left join private.personality_question_evidence e
        on (e.user_id,e.import_id,e.question_id,e.receipt)=
           (q.user_id,q.import_id,q.question_id,v.proof->>'receipt')
     where p.user_id=p_owner and q.import_id=p_import_id and p.prediction_sha256 is null
       and p.selection_version=private.personality_card_selection()
       and v.proof->>'revision'=p.revision and v.proof->'policy'=p.policy
       and v.proof->>'stage'='preview'
       and (q.answer is not null or q.neutral_at is not null or
            (q.revision=p.revision and q.prediction_sha256 is null and p.preview_override is null
             and e.receipt is not null))
$$;
revoke all on function private.personality_preview_versions(uuid,uuid) from public,anon,authenticated;

-- A complete, small ordered manifest handles withdrawals and graph order.
-- Only changed bodies and displays cross the wire. A scope-only transition
-- binds the existing proof and display to a new receipt, with the same checks
-- as activation. Return -1 on a missing base. Never guess a previous witness.
create or replace function private.apply_personality_preview(
    p_owner uuid, p_import_id uuid, p_revision text, p_order jsonb, p_cards jsonb, p_items jsonb
) returns integer language plpgsql security invoker set search_path = '' as $$
declare
    ids text[];
    preview text;
    rebound jsonb;
    displays jsonb;
    has_changes boolean;
    playable integer;
begin
    if not private.current_personality_writer() then return null; end if;
    if jsonb_typeof(p_order) is distinct from 'array'
       or jsonb_typeof(p_cards) is distinct from 'array'
       or jsonb_typeof(p_items) is distinct from 'array' then return null; end if;

    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found or p_revision is null then return null; end if;
    select s.preview into preview from private.personality_question_scope(p_owner,p_import_id,p_revision) s
     where p_revision in (s.input_revision,s.preview) and s.fingerprint is null;
    if not found or exists (
        select from private.personality_preview_refreshes r
         where r.user_id=p_owner and r.import_id=p_import_id
           and r.policy_version=private.personality_card_selection()
           and r.input_revision=private.personality_revision(p_owner)
           and not exists (select from private.personality_jobs j where j.user_id=r.user_id)
    ) then return null; end if;

    if exists (
        select from jsonb_array_elements(p_order) a(o)
         where jsonb_typeof(o->'id') is distinct from 'string' or o->>'id' !~ '^Q[0-9a-f]{24}$'
            or jsonb_typeof(o->'receipt') is distinct from 'string' or o->>'receipt' !~ '^[0-9a-f]{64}$'
    ) or exists (select from jsonb_array_elements(p_order) a(o) group by o->>'id' having count(*)>1)
      or exists (select from jsonb_array_elements(p_order) a(o) group by o->>'receipt' having count(*)>1)
    then return null; end if;


    select coalesce(array_agg(o->>'id' order by n),'{}') into ids
      from jsonb_array_elements(p_order) with ordinality a(o,n);

    -- Only the revision, dependencies and inventory may change without
    -- retransmitting the witness. Recompute the canonical digest on the server.
    if exists(select from jsonb_array_elements(p_order) a(o) where o ? 'base') then
        if exists(select from jsonb_array_elements(p_order) a(o) where o ? 'base' and
              (jsonb_typeof(o->'dependencies') is distinct from 'array'
               or jsonb_typeof(o->'inventory_sources') is distinct from 'array'
               or jsonb_typeof(o->'base') is distinct from 'string'))
        then return null; end if;
        with updates as materialized (
            select o from jsonb_array_elements(p_order) a(o) where o ? 'base'
        ), bound as materialized (
            select o,q.question_id,q.question,q.concept_key,p.policy,e.evidence,
                   private.bind_personality_preview(p_owner,p_import_id,p_revision,
                       (q.provenance-array['revision','import_id','receipt']) ||
                       jsonb_build_object('dependencies',o->'dependencies',
                                          'inventory_sources',o->'inventory_sources')) proof
              from updates
              join private.personality_questions q on q.user_id=p_owner and q.import_id=p_import_id
               and q.question_id=o->>'id' and q.provenance->>'receipt'=o->>'base'
              join private.personality_card_policies p using(user_id,question_id)
              join private.personality_question_evidence e
                on (e.user_id,e.import_id,e.question_id,e.receipt)=
                   (q.user_id,q.import_id,q.question_id,o->>'base')
             where p.selection_version=private.personality_card_selection()
               and p.revision=q.revision and p.preview_override is null
               and p.prediction_sha256 is null and q.prediction_sha256 is null
        )
        select jsonb_agg(policy||jsonb_build_object('id',question_id,'question',question,
                'concept_key',concept_key,'skip_if_yes','[]'::jsonb,'sources',o->'dependencies','provenance',proof)),
               jsonb_agg(jsonb_build_object('receipt',proof->>'receipt','evidence',evidence))
          into rebound,displays from bound where proof->>'receipt'=o->>'receipt';
        if jsonb_array_length(rebound) is distinct from
           (select count(*) from jsonb_array_elements(p_order) a(o) where o ? 'base')
        then return -1; end if;
        p_cards := p_cards || rebound;
        p_items := p_items || displays;
    end if;

    -- 0508 and 0518 validate new nodes. Keep the graph checks below global.
    if jsonb_array_length(p_cards)<>jsonb_array_length(p_items)
       or exists (select from jsonb_array_elements(p_cards) a(c)
                   group by c->>'id' having count(*)<>1)
       or exists (select from jsonb_array_elements(p_items) a(i)
                   group by i->>'receipt' having count(*)<>1)
       or exists (
        with ordered as materialized (
            select o->>'id' as id,o->>'receipt' as receipt from jsonb_array_elements(p_order) a(o)
        )
        select from jsonb_array_elements(p_cards) a(c)
          left join jsonb_array_elements(p_items) b(i) on i->>'receipt'=c#>>'{provenance,receipt}'
          left join ordered m on m.id=c->>'id' and m.receipt=i->>'receipt'
          left join private.personality_question_evidence e
            on (e.user_id,e.import_id,e.question_id,e.receipt)=
               (p_owner,p_import_id,c->>'id',i->>'receipt')
         where i is null or (i ? 'id' and i->'id' is distinct from c->'id')
            or m.id is null or jsonb_typeof(c->'id') is distinct from 'string'
            or jsonb_typeof(c->'question') is distinct from 'string'
            or length(c->>'question') not between 1 and 160 or right(c->>'question',1)<>'?'
            or c->>'concept_key' !~ '^C[0-9a-f]{32}$'
            or jsonb_typeof(c#>'{provenance,model}') is distinct from 'string'
            or c#>>'{provenance,model}' !~ '[^[:space:]]'
            or jsonb_typeof(c#>'{provenance,receipt}') is distinct from 'string'
            or jsonb_typeof(c#>'{provenance,evidence_ids}') is distinct from 'array'
            or c#>'{provenance,evidence_ids}' = '[]'::jsonb
            or (p_revision=preview and (coalesce(c->'sources','[]')='[]' or exists (
                select from jsonb_array_elements_text(c->'sources') a(src)
                  left join public.source_connections l on l.source=a.src and l.user_id=p_owner
                 group by a.src having count(*)>1 or count(l.source)=0 or a.src in ('photos','user'))))
            or (c->'provenance' @> jsonb_build_object('owner',p_owner,'import_id',p_import_id,
                 'revision',p_revision,'stage','preview','schema','written-swipe-v1',
                 'prediction_sha256',null,'wording_sha256',encode(sha256(convert_to(c->>'question','UTF8')),'hex'),'question_id',c->>'id',
                 'concept_key',c->>'concept_key','skip_if_yes',coalesce(c->'skip_if_yes','[]'))) is not true
            or jsonb_typeof(coalesce(c->'sources','[]')) is distinct from 'array'
            or coalesce(c->'sources','[]') is distinct from c#>'{provenance,dependencies}'
            or to_jsonb(private.personality_evidence_ids(i->'evidence'))
                  is distinct from c#>'{provenance,evidence_ids}'
            or (e.receipt is not null and e.evidence is distinct from i->'evidence')
    ) then return null; end if;


    -- Never expand a retained proof into a replacement deck. Resolve every
    -- omission at its exact version, under the same lock used by answers.
    with prior as materialized (
        select * from private.personality_preview_versions(p_owner,p_import_id)
         where revision=p_revision
    ), incoming as materialized (
        select c->>'id' as id from jsonb_array_elements(p_cards) a(c)
    ), manifest as materialized (
        select o->>'id' as id, o->>'receipt' as receipt,ord
          from jsonb_array_elements(p_order) with ordinality a(o,ord)
    )
    select case when bool_or(p.question_id is null and i.id is null) then null
                else coalesce(bool_or(p.slot is distinct from m.ord),false) end
      into has_changes from manifest m
      left join prior p on p.question_id=m.id and p.receipt=m.receipt
      left join incoming i on i.id=m.id;
    if has_changes is null then return -1; end if;

    if has_changes or (select count(*) from private.personality_card_policies where user_id=p_owner)
         <>cardinality(ids) or exists (
         select from private.personality_questions q where q.user_id=p_owner
          and (q.import_id<>p_import_id or
              (q.answer is null and q.neutral_at is null and not q.question_id=any(ids))))
    then
        -- 0516's receipt checks apply to changed nodes. Check the edges
        -- against the entire ordered graph, including retained children.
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
        ) then return null; end if;

        -- Every parent, even an already answered one, is projected before
        -- its children. No missing parent, cycle, duplicate or contradictory
        -- edge. A genre can open an artist. Only participation opens enjoyment.
        if exists (
            with changed as materialized (
                select c->>'id' as id,c-'provenance' as card,c#>>'{provenance,intent}' as intent
                  from jsonb_array_elements(p_cards) a(c)
            ), incoming as materialized (
                select m.id,coalesce(d.card->>'category',p.policy->>'category') as kind,
                       coalesce(d.intent,p.preview_override#>>'{provenance,intent}',q.provenance->>'intent') as intent,
                       m.ord,coalesce(d.card,p.policy || jsonb_build_object('question',q.question,
                         'concept_key',q.concept_key)) as c
                  from unnest(ids) with ordinality m(id,ord)
                  left join changed d using(id)
                  left join private.personality_card_policies p on p.user_id=p_owner and p.question_id=m.id
                  left join private.personality_questions q using(user_id,question_id)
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
        ) then return null; end if;


        insert into private.personality_concept_aliases(user_id,question_id,concept_key)
        select p_owner,c->>'id',c->>'concept_key' from jsonb_array_elements(p_cards) a(c)
        on conflict (user_id,question_id) do nothing;

        delete from private.personality_questions q where q.user_id=p_owner and
            (q.import_id<>p_import_id or (q.answer is null and q.neutral_at is null and not q.question_id=any(ids)));

        -- Original tap, token, evidence and question stay together permanently.
        insert into private.personality_questions as q
            (user_id,import_id,revision,prediction_sha256,question_id,card_id,ordinal,question,
             skip_if_yes,concept_key,provenance)
        select p_owner,p_import_id,p_revision,null,m.id,'Q'||left(replace(gen_random_uuid()::text,'-',''),24),
               m.ord,c->>'question','{}',c->>'concept_key',c->'provenance'
          from jsonb_array_elements(p_cards) a(c)
          join unnest(ids) with ordinality m(id,ord) on m.id=c->>'id'
        on conflict (user_id,question_id) do update
           set revision=p_revision,prediction_sha256=null,card_id=excluded.card_id,ordinal=excluded.ordinal,
               question=excluded.question,skip_if_yes='{}',concept_key=excluded.concept_key,provenance=excluded.provenance
         where q.answer is null and q.neutral_at is null and
               (q.revision,q.prediction_sha256,q.provenance) is distinct from
               (excluded.revision,excluded.prediction_sha256,excluded.provenance);
        update private.personality_questions q set ordinal=m.ord
          from unnest(ids) with ordinality m(id,ord)
         where q.user_id=p_owner and q.question_id=m.id and q.ordinal<>m.ord
           and q.answer is null and q.neutral_at is null;
        -- A retired, unanswered spelling may have only an old alias left.
        update private.personality_concept_aliases a set concept_key=c->>'concept_key'
          from jsonb_array_elements(p_cards) item(c)
         where a.user_id=p_owner and a.question_id=c->>'id'
           and c#>>'{provenance,intent}'='activity_preference'
           and a.concept_key<>c->>'concept_key'
           and not exists (select from private.personality_response_history h
                            where h.user_id=a.user_id and h.question_id=a.question_id);
        delete from private.personality_preview_refreshes where user_id=p_owner;


        -- Temporarily free moved positions under the unique owner/ordinal key.
        delete from private.personality_card_policies
         where user_id=p_owner and not question_id=any(ids);
        update private.personality_card_policies p set ordinal=-p.ordinal
          from unnest(ids) with ordinality m(id,ord)
         where p.user_id=p_owner and p.question_id=m.id and p.ordinal<>m.ord;
        insert into private.personality_card_policies as p
            (user_id,question_id,revision,prediction_sha256,ordinal,policy,skip_if_yes,selection_version,preview_override)
        select p_owner,c->>'id',p_revision,null,ord::integer,c#>'{provenance,policy}',
               '{}'::text[],private.personality_card_selection(),
               case when (q.answer is not null or q.neutral_at is not null)
                         and q.provenance is distinct from c->'provenance' then c end
          from jsonb_array_elements(p_cards) a(c)
          join unnest(ids) with ordinality m(id,ord) on m.id=c->>'id'
          join private.personality_questions q on q.user_id=p_owner and q.question_id=c->>'id'
        on conflict (user_id,question_id) do update
           set ordinal=excluded.ordinal,revision=excluded.revision,prediction_sha256=null,policy=excluded.policy,
               skip_if_yes=excluded.skip_if_yes,selection_version=excluded.selection_version,
               preview_override=excluded.preview_override
         where p.ordinal<>excluded.ordinal or (p.revision,p.prediction_sha256,p.policy,p.skip_if_yes,p.selection_version,p.preview_override)
            is distinct from (excluded.revision,excluded.prediction_sha256,excluded.policy,excluded.skip_if_yes,
                              excluded.selection_version,excluded.preview_override);


        update private.personality_card_policies p set ordinal=m.ord
          from unnest(ids) with ordinality m(id,ord)
         where p.user_id=p_owner and p.question_id=m.id and p.ordinal<0;
        -- Changed displays were checked above against their bound receipts.
        -- Retained receipts already have a matching row. Apply 0512's writes
        -- to the delta without loading those unchanged evidence documents.
        insert into private.personality_question_evidence(user_id,import_id,question_id,receipt,evidence)
        select p_owner,p_import_id,q.question_id,item->>'receipt',item->'evidence'
          from private.personality_questions q
          join jsonb_array_elements(p_items) a(item) on item->>'receipt'=q.provenance->>'receipt'
         where q.user_id=p_owner and q.import_id=p_import_id and q.answer is null and q.neutral_at is null
        on conflict do nothing;
        delete from private.personality_question_evidence d
         where d.user_id=p_owner
           and not exists (select from private.personality_questions q
                            where (q.user_id,q.import_id,q.question_id,q.provenance->>'receipt')=
                                  (d.user_id,d.import_id,d.question_id,d.receipt))
           and not exists (select from private.personality_response_history h
                            where (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')=
                                  (d.user_id,d.import_id,d.question_id,d.receipt));

        insert into public.personality_question_signals(user_id,import_id) values(p_owner,p_import_id)
        on conflict (user_id) do update set import_id=excluded.import_id,changed_at=clock_timestamp();
    end if;

    select count(*) into playable from private.visible_personality_questions(p_owner,p_import_id)
     where revision=p_revision and prediction_sha256 is null;
    return playable;
end;
$$;
revoke all on function private.apply_personality_preview(uuid,uuid,text,jsonb,jsonb,jsonb)
    from public,anon,authenticated;

commit;
