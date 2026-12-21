-- A reviewed non-photo group may arrive before or after any of its peers.
-- Keep one ordered preview per import and revision. Existing 0511/0512
-- validation and the ordinary sealed replacement remain authoritative.
begin;
set local lock_timeout = '3s';

-- An already answered question retains its original immutable receipt in
-- personality_questions. Only in that case might this preview need a
-- different signed parent projection to revalidate the next appended group.
alter table private.personality_card_policies
    add column if not exists preview_override jsonb;

-- NULL rejects a stale or invalid publication. Zero is a valid, currently
-- exhausted deck. The count is after aliases, deferrals, and all parent gates.
create or replace function private.merge_personality_preview(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_items jsonb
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
         where i is null or c->>'policy_version' is distinct from 'written-card-policy-v2'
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
       and p.prediction_sha256 is null and p.policy->>'policy_version'='written-card-policy-v2';

    -- Keep existing positions and tokens on append. If a refreshed group
    -- changes an existing card's edges, put its complete ordered graph first
    -- so both its new parents and any retained children stay in order.
    with old as (
        select c->>'id' as id,c,ord from jsonb_array_elements(previous) with ordinality a(c,ord)
    ), incoming as (
        select c->>'id' as id,c||jsonb_build_object('skip_if_yes',coalesce(c->'skip_if_yes','[]')) as c,ord
          from jsonb_array_elements(p_cards) with ordinality a(c,ord)
    ), plays as (
        select lower(c->>'question') as wording from old where c#>>'{provenance,intent}'='game_experience'
        union
        select lower(c->>'question') from incoming where c#>>'{provenance,intent}'='game_experience'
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
            -- An independent game-preference panel must never erase a gate.
            when o.c#>>'{provenance,intent}'='game_preference' and o.c ? 'requires_yes'
             and n.c#>>'{provenance,intent}'='game_preference' and not (n.c ? 'requires_yes')
            then o.c
            else coalesce(n.c,o.c) end as c
        from old o full join incoming n using(id)
    ), eligible as (
        -- When a play question appears in another group, withhold the
        -- ungated preference until the worker signs its conditional form.
        -- Never edit a receipt to invent a prerequisite.
        select * from combined
         where c#>>'{provenance,intent}' is distinct from 'game_preference'
            or c ? 'requires_yes' or not exists (
                select from plays where wording=lower('Have you ever played '||
                    substr(c->>'question',length('Do you like ')+1)))
    ), reorder as (
        select exists (select from eligible where prior is not null and
                      (original->'skip_if_yes' is distinct from c->'skip_if_yes'
                       or original#>'{provenance,policy}' is distinct from c#>'{provenance,policy}')) as needed
    )
    select coalesce(jsonb_agg(c order by case when needed then fresh else prior end nulls last,
                                         prior,fresh),'[]')
      into merged from eligible cross join reorder;

    if merged<>previous then
        -- 0508 changes a pending row only if its fields differ. An identical
        -- retry skips all writes, including the Realtime wakeup.
        if not private.replace_personality_questions(p_owner,p_import_id,p_revision,merged,null)
        then return null; end if;

        update private.personality_card_policies p set preview_override=c
          from jsonb_array_elements(merged) a(c)
          join private.personality_questions q on q.user_id=p_owner and q.question_id=c->>'id'
         where p.user_id=p_owner and p.question_id=q.question_id
           and (q.answer is not null or q.neutral_at is not null)
           and q.provenance is distinct from c->'provenance';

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
revoke all on function private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb)
    from public,anon,authenticated;
commit;
