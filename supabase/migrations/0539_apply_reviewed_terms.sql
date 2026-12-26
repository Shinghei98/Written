-- Keep the source cache and the user's assertions intact. On every authorized
-- read, hide ineligible subjects and pool their weight for the profile denominator.
-- Revisions after 0538 replace only term_eligible, so a reversal also works on hits.
begin;

create or replace function semantic_private.profile_terms(raw_terms jsonb)
returns jsonb language sql immutable strict set search_path = ''
as $$
  with classified as (
    select t, pos, t->>'label' as label, t->>'block' as block,
      case
        when t->>'kind' = 'music_genre' then 'musicGenre'
        when t->>'kind' = 'work_genre' then 'workGenre'
        when (t->>'kind' = 'genre' or t->>'kind' is null) and t->>'category' = 'genre'
          then 'musicGenre'
        when t->>'kind' = 'genre' and t->>'hub' = 'hub:music' then 'musicGenre'
        when t->>'kind' = 'genre' and t->>'hub' in
             ('hub:games_play', 'hub:film_video', 'hub:arts_live', 'hub:ideas_learning') then 'workGenre'
        when t->>'kind' in ('concept', 'topic', 'subject')
          or (t->>'kind' is null and t->>'category' in ('subject', 'subject_language')) then 'concept'
      end as scope
    from jsonb_array_elements(raw_terms) with ordinality as items(t,pos)
  ), marked as (
    select *, coalesce(semantic_private.term_eligible(scope, label), true)
      and (scope is distinct from 'concept' or t->>'hub' is distinct from 'hub:music'
           or semantic_private.term_eligible('musicGenre', label)) as allowed
    from classified
  ), visible as (
    select coalesce(jsonb_agg(
      case when block like 'genre:%' and not semantic_private.term_eligible('musicGenre', substr(block,7))
           then t - 'block' else t end order by pos), '[]'::jsonb) as terms
    from marked where allowed
  ), hidden as (
    -- Match the client's max weight per repeated (kind, normalized label).
    select max(coalesce((t->>'score')::numeric, 1)) as weight
    from marked where not allowed
    group by coalesce(t->>'kind', t->>'category'), lower(btrim(label))
  )
  select terms || coalesce((
    select jsonb_build_array(jsonb_build_object(
      'label', 'Other', 'kind', 'context_only', 'category', 'other', 'score', sum(weight)))
    from hidden where weight > 0 having count(*) > 0
  ), '[]'::jsonb)
  from visible;
$$;
revoke all on function semantic_private.profile_terms(jsonb) from public, anon, authenticated;

-- Preserve the generation, expiry and cold-miss behavior of 0485, and the
-- artist source restrictions added to the conversation trigger by 0163.
do $migration$
declare
    cache text := pg_get_functiondef('semantic_private.cached_matching_terms(uuid,boolean)'::regprocedure);
    opener text := pg_get_functiondef('public.seed_icebreaker()'::regprocedure);
    genre_filter text := $anchor$where btrim(g) <> ''$anchor$;
begin
    if position('semantic_private.profile_terms(' in cache) = 0 then
        if position('return hit;' in cache) = 0 or position('return fresh;' in cache) = 0 then
            raise exception 'Unexpected matching terms cache definition';
        end if;
        cache := replace(cache, 'return hit;', 'return semantic_private.profile_terms(hit);');
        execute replace(cache, 'return fresh;', 'return semantic_private.profile_terms(fresh);');
    end if;
    if position('semantic_private.term_eligible(' in opener) = 0 then
        if position(genre_filter in opener) = 0 then
            raise exception 'Unexpected icebreaker genre selection';
        end if;
        execute replace(opener, genre_filter,
            genre_filter || $filter$ and semantic_private.term_eligible('musicGenre',g)$filter$);
    end if;
end;
$migration$;
commit;
