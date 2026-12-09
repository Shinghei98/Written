-- After 0489, SQL selects expired YouTube keys and the Storage API erases them.
-- Exercise selection without submitting any physical delete request.
begin;
do $$
declare
    test_owner text := '00000000-0000-4000-8000-00000000a11c';
    old_stamp text := (extract(epoch from now() - interval '31 days') * 1000)::bigint::text;
    new_stamp text := (extract(epoch from now() - interval '2 days') * 1000)::bigint::text;
    run_id text := '_00000000-0000-4000-8000-00000000b0b0';
    expected text[];
    selected text[];
begin
    expected := array[
      test_owner || '/youtube__videos__' || old_stamp || '.json.gz',
      test_owner || '/youtube__' || old_stamp || run_id || '__page-1.json.gz',
      test_owner || '/youtube__' || old_stamp || run_id || '__manifest.json.gz',
      test_owner || '/youtube__legacy__5.json.gz'
    ];
    insert into storage.objects (bucket_id, name, owner_id, created_at)
    values
      ('raw-source-archives', expected[1], test_owner, now()),
      ('raw-source-archives', expected[2], test_owner, now()),
      ('raw-source-archives', expected[3], test_owner, now()),
      ('raw-source-archives', expected[4], test_owner, now() - interval '31 days'),
      ('raw-source-archives', test_owner || '/youtube__videos__' || new_stamp || '.json.gz', test_owner, now()),
      ('raw-source-archives', test_owner || '/apple_music__library__' || old_stamp || '.json.gz',
       test_owner, now() - interval '400 days'),
      ('raw-source-archives', test_owner || '/youtube__likes__backup/' || old_stamp || '.json.gz',
       test_owner, now() - interval '31 days'),
      ('raw-source-archives', '00000000-0000-4000-8000-00000000b0b0/youtube__videos__' || new_stamp || '.json.gz',
       '00000000-0000-4000-8000-00000000b0b0', now());

    select array_agg(object_key order by object_key) into selected
      from public.expired_youtube_raw_archive_keys(100)
     where split_part(object_key, '/', 1) = test_owner;
    if cardinality(selected) <> 4 or not (selected @> expected) or selected is null then
        raise exception 'Wrong objects selected for YouTube retention: %', selected;
    end if;
    if (select count(*) from storage.objects where split_part(name, '/', 1) = test_owner) <> 7 then
        raise exception 'The expiry selector must not delete storage metadata';
    end if;
    if has_function_privilege('anon', 'public.expired_youtube_raw_archive_keys(integer)', 'execute')
      or has_function_privilege('authenticated', 'public.expired_youtube_raw_archive_keys(integer)', 'execute')
      or not has_function_privilege('service_role', 'public.expired_youtube_raw_archive_keys(integer)', 'execute') then
        raise exception 'The expiry selector must be restricted to service_role';
    end if;
end;
$$;
-- Clients erase through the Storage API with their ordinary owner-scoped
-- credentials. Preserve the check that another account's objects are invisible.
set local role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-4000-8000-00000000a11c', true);
do $$
begin
    if (select count(*) from storage.objects where bucket_id = 'raw-source-archives') <> 7 then
        raise exception 'The owner should see exactly their own raw archives';
    end if;
    if exists (
        select from storage.objects
         where bucket_id = 'raw-source-archives'
           and split_part(name, '/', 1) <> '00000000-0000-4000-8000-00000000a11c'
    ) then
        raise exception 'A different account was visible through archive RLS';
    end if;
end;
$$;
reset role;
rollback;
