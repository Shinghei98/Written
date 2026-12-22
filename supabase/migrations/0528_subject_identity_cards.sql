-- A new generation hides superseded decks through the existing reader and
-- writer gates. Historical swipes, receipts and private evidence stay intact.
begin;
set local lock_timeout = '3s';

create or replace function private.personality_card_selection()
returns text language sql stable security invoker set search_path = '' as $$
    select 'written-cards-15'::text
$$;

-- The selector resolves an identity once. The publisher requires its signed
-- result on every creator card, including replayed cards.
create or replace function private.current_personality_card(c jsonb)
returns boolean language sql stable security invoker set search_path = '' as $$
    select coalesce(
        c->>'policy_version'='written-card-policy-v2'
        and v->>'selection'=c->>'policy_version'
        and v#>>'{ontology,selection_version}'=private.personality_card_selection()
        and v->>'stage'='sealed' and v->>'prediction_sha256' ~ '^[0-9a-f]{64}$'
        and v#>'{ontology,selected}'='true'::jsonb
        and v#>>'{ontology,decision}'=case when c ? 'requires_yes' then 'conditional' else 'ready' end
        and v#>>'{ontology,comparison_only}' is distinct from 'true'
        and coalesce(c->'skip_if_yes','[]')='[]' and v->'skip_if_yes'='[]'
        and not (c ?| array['inherit_ids','auto_verify_ids','topic_pair','_refresh','requires_any_yes','artist_type','music_rank'])
        and not (v ?| array['topic_pair','pair_snapshot','_refresh','artist_type','music_rank'])
        and v->'policy'=(select jsonb_object_agg(k,val) from jsonb_each(c) fields(k,val)
                          where k in ('policy_version','category','requires_yes'))
        and (not (c ? 'requires_yes') or
             (kind in ('topic','activity','game') and jsonb_typeof(c->'requires_yes')='string'))
        and (case when kind='city' then intent='place_visit'
                  when kind in ('activity','game') then
                      intent=kind||case when c ? 'requires_yes' then '_preference' else '_experience' end
                  when kind='occasion' then intent='activity_experience'
                  when kind in ('cuisine','topic') then intent='concept_preference'
                  when kind='creator' then intent='person_preference'
                      and v#>'{structure,nonmusic_identity}'='true'::jsonb
                  when kind='screen' then intent='screen_experience'
                  when kind='book' then intent='book_experience' end),false)
      from (values (c->'provenance',c->>'category',c#>>'{provenance,intent}')) as x(v,kind,intent)
$$;

commit;
