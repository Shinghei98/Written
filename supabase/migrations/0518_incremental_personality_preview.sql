-- One authoritative order for non-photo and full-revision previews. The
-- worker sends only changed cards and witnesses. Resolve omissions by exact
-- receipt, never by question identity alone. A missing base requests a full
-- resend (-1). NULL rejects the transaction. Zero is a valid empty deck.
begin;
set local lock_timeout = '3s';

create or replace function private.apply_personality_preview(
    p_owner uuid, p_import_id uuid, p_revision text, p_order jsonb, p_cards jsonb, p_items jsonb
) returns integer language plpgsql security invoker set search_path = '' as $$
declare
    deck jsonb;
    identical boolean;
    playable integer;
begin
    if jsonb_typeof(p_order) is distinct from 'array'
       or jsonb_typeof(p_cards) is distinct from 'array'
       or jsonb_typeof(p_items) is distinct from 'array' then return null; end if;

    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found or not exists (
        select from private.personality_question_scope(p_owner,p_import_id,p_revision) s
         where p_revision in (s.input_revision,s.preview) and s.fingerprint is null
    ) or exists (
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

    -- Require one matching evidence payload per card, including full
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
         where i is null or (i ? 'id' and i->'id' is distinct from c->'id')
            or not exists (select from jsonb_array_elements(p_order) a(o)
                            where o->'id'=c->'id' and o->>'receipt'=i->>'receipt')
            or (c->'provenance' @> jsonb_build_object('owner',p_owner,'import_id',p_import_id,
                 'revision',p_revision,'stage','preview','question_id',c->>'id',
                 'concept_key',c->>'concept_key','skip_if_yes',coalesce(c->'skip_if_yes','[]'))) is not true
            or jsonb_typeof(coalesce(c->'sources','[]')) is distinct from 'array'
            or coalesce(c->'sources','[]') is distinct from c#>'{provenance,dependencies}'
            or to_jsonb(private.personality_evidence_ids(i->'evidence'))
                  is distinct from c#>'{provenance,evidence_ids}'
            or (e.receipt is not null and e.evidence is distinct from i->'evidence')
    ) then return null; end if;

    -- The original question/receipt remains immutable after a swipe. Use
    -- 0516's projection instead when the answered ancestor has been rebound.
    with prior as (
        select p.question_id, p.ordinal,
               coalesce(p.preview_override,p.policy||jsonb_build_object(
                   'id',q.question_id,'question',q.question,'concept_key',q.concept_key,
                   'sources',q.provenance->'dependencies','skip_if_yes',p.skip_if_yes,
                   'provenance',q.provenance)) as card
          from private.personality_card_policies p
          join private.personality_questions q using(user_id,question_id)
         where p.user_id=p_owner and q.import_id=p_import_id and p.revision=p_revision
           and p.prediction_sha256 is null and p.selection_version=private.personality_card_selection()
           and (q.answer is not null or q.neutral_at is not null or
                (q.revision=p_revision and q.prediction_sha256 is null and q.provenance->'policy'=p.policy
                 and exists (select from private.personality_question_evidence e
                              where (e.user_id,e.import_id,e.question_id,e.receipt)=
                                    (q.user_id,q.import_id,q.question_id,q.provenance->>'receipt'))))
    )
    select coalesce(jsonb_agg(coalesce(c,p.card) order by ord),'[]'),
           coalesce(bool_and(p.ordinal is not distinct from ord
               and (c is null or ('{"skip_if_yes":[],"sources":[]}'::jsonb||c)
                                  =('{"skip_if_yes":[],"sources":[]}'::jsonb||p.card))),true)
      into deck,identical
      from jsonb_array_elements(p_order) with ordinality a(o,ord)
      left join jsonb_array_elements(p_cards) b(c) on c->>'id'=o->>'id'
      left join prior p on p.question_id=o->>'id' and p.card#>>'{provenance,receipt}'=o->>'receipt';
    if deck @> '[null]' then return -1; end if;

    -- Retry after an acknowledgement was lost. Do not signal the phone,
    -- change a card token or touch aliases when the projection is identical.
    if not identical
       or (select count(*) from private.personality_card_policies where user_id=p_owner)
            <>jsonb_array_length(p_order)
       or exists (select from private.personality_questions q where q.user_id=p_owner
                   and q.answer is null and q.neutral_at is null
                   and not exists (select from jsonb_array_elements(p_order) a(o)
                                    where o->>'id'=q.question_id))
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
            with incoming as materialized (
                select c->>'id' as id, c->>'category' as kind, c#>>'{provenance,intent}' as intent, ord, c
                  from jsonb_array_elements(deck) with ordinality a(c,ord)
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

        if not private.store_personality_questions_0508(p_owner,p_import_id,p_revision,deck,null)
        then return null; end if;
        -- A retired, unanswered spelling may have only an old alias left.
        update private.personality_concept_aliases a set concept_key=c->>'concept_key'
          from jsonb_array_elements(p_cards) item(c)
         where a.user_id=p_owner and a.question_id=c->>'id'
           and c#>>'{provenance,intent}'='activity_preference'
           and a.concept_key<>c->>'concept_key'
           and not exists (select from private.personality_response_history h
                            where h.user_id=a.user_id and h.question_id=a.question_id);
        delete from private.personality_preview_refreshes where user_id=p_owner;

        -- Free moved slots first (ordinal is unique per owner). Keep rows
        -- whose policy and position survive a batch, including answered ones.
        delete from private.personality_card_policies p
         where p.user_id=p_owner and not exists (
            select from jsonb_array_elements(p_order) with ordinality a(o,ord)
             where o->>'id'=p.question_id and ord=p.ordinal
         );
        insert into private.personality_card_policies as p
            (user_id,question_id,revision,prediction_sha256,ordinal,policy,skip_if_yes,selection_version,preview_override)
        select p_owner,c->>'id',p_revision,null,ord::integer,c#>'{provenance,policy}',
               '{}'::text[],private.personality_card_selection(),
               case when (q.answer is not null or q.neutral_at is not null)
                         and q.provenance is distinct from c->'provenance' then c end
          from jsonb_array_elements(deck) with ordinality a(c,ord)
          join private.personality_questions q on q.user_id=p_owner and q.question_id=c->>'id'
        on conflict (user_id,question_id) do update
           set revision=excluded.revision,prediction_sha256=null,policy=excluded.policy,
               skip_if_yes=excluded.skip_if_yes,selection_version=excluded.selection_version,
               preview_override=excluded.preview_override
         where (p.revision,p.prediction_sha256,p.policy,p.skip_if_yes,p.selection_version,p.preview_override)
            is distinct from (excluded.revision,excluded.prediction_sha256,excluded.policy,excluded.skip_if_yes,
                              excluded.selection_version,excluded.preview_override);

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
    end if;

    select count(*) into playable from private.visible_personality_questions(p_owner,p_import_id)
     where revision=p_revision and prediction_sha256 is null;
    return playable;
end;
$$;
revoke all on function private.apply_personality_preview(uuid,uuid,text,jsonb,jsonb,jsonb)
    from public,anon,authenticated;

commit;
