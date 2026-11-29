-- 0488 — `api.am_collaborator()` answers both ways, and only about its caller.
--
-- **The gate for internal testers' library photo copies.** `0488`'s storage
-- policies call it on every write to `library-photos`, so a wrong answer is
-- either a real user's photographs landing in the team's bucket or the team's
-- uploads refused. A predicate is not believed until it has been seen answering
-- both true and false over real rows — this file is that sighting:
--
--   1. a collaborator is told yes;
--   2. a signed-in account that is not one is told no;
--   3. nobody signed in is told no;
--   4. anon cannot call it at all, authenticated can;
--   5. the bucket it guards is private.
--
-- Seeds its own rows and rolls back.

begin;

do $$
declare
  collab   uuid := '00000000-0000-4000-8000-0000000c0488';
  stranger uuid := '00000000-0000-4000-8000-0000000d0488';
  answer   boolean;
begin
  insert into auth.users (id, email) values
    (collab, 'collab-0488@example.invalid'),
    (stranger, 'stranger-0488@example.invalid')
  on conflict (id) do nothing;
  insert into private.collaborators (user_id, note) values (collab, '0488 contract')
  on conflict do nothing;

  -- Both claim forms, for 0230's reason: the replay image's `auth.uid()` reads
  -- the singular setting, production's reads the JSON.
  perform set_config('request.jwt.claim.sub', collab::text, true);
  perform set_config('request.jwt.claims', json_build_object('sub', collab)::text, true);
  select api.am_collaborator() into answer;
  if answer is not true then
    raise exception '0488: a collaborator was told %', answer;
  end if;

  perform set_config('request.jwt.claim.sub', stranger::text, true);
  perform set_config('request.jwt.claims', json_build_object('sub', stranger)::text, true);
  select api.am_collaborator() into answer;
  if answer is not false then
    raise exception '0488: a non-collaborator was told %', answer;
  end if;

  perform set_config('request.jwt.claim.sub', '', true);
  perform set_config('request.jwt.claims', '', true);
  select api.am_collaborator() into answer;
  if answer is not false then
    raise exception '0488: nobody signed in was told %', answer;
  end if;

  if has_function_privilege('anon', 'api.am_collaborator()', 'execute') then
    raise exception '0488: anon can call api.am_collaborator()';
  end if;
  if not has_function_privilege('authenticated', 'api.am_collaborator()', 'execute') then
    raise exception '0488: authenticated cannot call api.am_collaborator()';
  end if;

  if exists (select 1 from storage.buckets where id = 'library-photos' and public) then
    raise exception '0488: library-photos is public';
  end if;
end $$;

rollback;
