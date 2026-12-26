-- A card starts its photo downloads as soon as the match gate opens.
-- A NULL terms value means "not cached yet". [] is a verified empty list.
-- Both reads use Explore's generation and expiration checks (0485). Even
-- a cache-only lookup can initialize a generation, so these RPCs are volatile.
begin;

create or replace function public.match_card(target uuid)
returns table(user_id uuid, display_name text, age integer, district text,
              photo_seeds integer[], photo_paths text[], interests jsonb,
              domains jsonb, top_subjects jsonb, terms jsonb)
language plpgsql volatile security definer set search_path = ''
as $$
begin
    if private.may_see_match((select auth.uid()), target) is not true then
        return;
    end if;
    return query
        select c.user_id, c.display_name, c.age, c.district, c.photo_seeds,
               c.photo_paths, c.interests, c.domains, c.top_subjects,
               semantic_private.cached_matching_terms(c.user_id, false)
        from public.discovery_cards c where c.user_id = target;
end;
$$;

-- A delayed request cannot reuse the earlier permission check. Require the
-- current relationship AND a still-published card before warming the cache.
create or replace function public.match_caption_terms(target uuid)
returns table(terms jsonb)
language plpgsql volatile security definer set search_path = ''
as $$
begin
    if private.may_see_match((select auth.uid()), target) is not true then
        return;
    end if;
    return query
        select semantic_private.cached_matching_terms(c.user_id, true)
        from public.discovery_cards c where c.user_id = target;
end;
$$;

revoke all on function public.match_card(uuid), public.match_caption_terms(uuid) from public, anon;
grant execute on function public.match_card(uuid), public.match_caption_terms(uuid) to authenticated, service_role;
notify pgrst, 'reload schema';
commit;
