-- Disposable database only. All Storage objects below are synthetic, and
-- pg_net cannot dispatch the fixture requests until commit. Roll back the lot.
begin;
do $$
declare
    owner_id uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    active text;
    retired text := owner_id::text || '/' || gen_random_uuid()::text;
    token uuid;
    expired uuid;
    batch jsonb;
    rejected boolean := false;
begin
    if has_function_privilege('authenticated','public.next_import_cleanup_batch(uuid,boolean)','execute')
       or has_function_privilege('anon','public.next_import_cleanup_batch(uuid,boolean)','execute')
       or not has_function_privilege('service_role','public.next_import_cleanup_batch(uuid,boolean)','execute')
       or has_function_privilege('authenticated','private.schedule_import_cleanup()','execute') then
        raise exception 'Cleanup must be service-only';
    end if;

    insert into auth.users(id,email) values
        (owner_id,owner_id::text||'@example.invalid'), (other_id,other_id::text||'@example.invalid');
    insert into private.import_storage_generations values (owner_id,gen_random_uuid());
    active := private.import_storage_root(owner_id);
    insert into storage.objects(bucket_id,name)
    select 'library-photos', owner_id::text || '/' || n || '.jpg' from generate_series(1,101) n;
    insert into storage.objects(bucket_id,name) values
        ('raw-source-archives',owner_id::text||'/same.gz'),
        ('library-photos',active||'/1.jpg'),
        ('raw-source-archives',active||'/same.gz'),
        ('library-photos',retired||'/1.jpg'),
        ('library-photos',other_id::text||'/1.jpg');

    insert into private.import_cleanup_config(worker_url)
    values ('https://fixture.supabase.co/functions/v1/import-cleanup');
    insert into private.import_cleanup_jobs(user_id, retired_root) values (owner_id,owner_id::text);
    perform private.schedule_import_cleanup();
    select ticket into strict expired from private.import_cleanup_jobs where user_id=owner_id;
    if expired is null then raise exception 'No delivery was scheduled'; end if;
    perform private.schedule_import_cleanup();
    if not exists (select from private.import_cleanup_jobs where ticket=expired and attempts=1) then
        raise exception 'Double dispatch while leased';
    end if;
    update private.import_cleanup_jobs set due_at=now()-interval '1 second' where ticket=expired;
    if public.next_import_cleanup_batch(expired) is not null then raise exception 'Expired claim accepted'; end if;
    perform private.schedule_import_cleanup();
    select ticket into strict token from private.import_cleanup_jobs
    where user_id=owner_id and attempts=2 and due_at >= now()+interval '4 minutes';
    if token = expired then raise exception 'Lease was reused'; end if;

    batch := public.next_import_cleanup_batch(token);
    if batch->>'bucket' is distinct from 'library-photos' or jsonb_array_length(batch->'keys') <> 100
       or public.next_import_cleanup_batch(token) is not null
       or exists (select from jsonb_array_elements_text(batch->'keys') k
                   where k !~ ('^'|| owner_id::text ||'/[0-9]+[.]jpg$')) then
        raise exception 'First claim leaked a folder, returned the wrong size or allowed replay';
    end if;
    -- Simulate Storage having removed the returned keys from the test index.
    delete from storage.objects where bucket_id=batch->>'bucket' and name in
        (select jsonb_array_elements_text(batch->'keys'));
    perform public.next_import_cleanup_batch((batch->>'ticket')::uuid,true);
    if not exists (select from private.import_cleanup_jobs where user_id=owner_id
                  and ticket is null and attempts=0 and due_at <= now()) then
        raise exception 'Bounded worker did not release its lease';
    end if;
    perform private.schedule_import_cleanup();
    select ticket into strict token from private.import_cleanup_jobs where user_id=owner_id;
    batch := public.next_import_cleanup_batch(token);
    if batch->>'bucket' is distinct from 'library-photos' or jsonb_array_length(batch->'keys') <> 1 then
        raise exception 'Last legacy photo missing';
    end if;
    delete from storage.objects where bucket_id=batch->>'bucket' and name=batch->'keys'->>0;
    batch := public.next_import_cleanup_batch((batch->>'ticket')::uuid);
    if batch->>'bucket' is distinct from 'raw-source-archives' or
       batch->'keys' is distinct from jsonb_build_array(owner_id::text||'/same.gz') then
        raise exception 'Legacy archive did not respect the retired root';
    end if;
    delete from storage.objects where bucket_id=batch->>'bucket' and name=batch->'keys'->>0;
    perform public.next_import_cleanup_batch((batch->>'ticket')::uuid);
    if not exists (select from private.import_cleanup_jobs where user_id=owner_id
                  and empty_since is not null and ticket is null and due_at > now()) then
        raise exception 'Missing second sweep';
    end if;
    update private.import_cleanup_jobs set empty_since=now()-interval '2 minutes',due_at=now()
        where user_id=owner_id;
    perform private.schedule_import_cleanup();
    select ticket into strict token from private.import_cleanup_jobs where user_id=owner_id;
    perform public.next_import_cleanup_batch(token);
    if exists (select from private.import_cleanup_jobs where user_id=owner_id) then
        raise exception 'Verified empty folder still queued';
    end if;

    insert into private.import_cleanup_jobs(user_id,retired_root) values (owner_id,retired),(owner_id,active);
    perform private.schedule_import_cleanup();
    select ticket into strict token from private.import_cleanup_jobs where retired_root=retired;
    batch := public.next_import_cleanup_batch(token);
    if batch->'keys' is distinct from jsonb_build_array(retired||'/1.jpg') then
        raise exception 'Second-generation cleanup selected outside the retired folder';
    end if;
    select ticket into strict token from private.import_cleanup_jobs where retired_root=active;
    begin
        perform public.next_import_cleanup_batch(token);
    exception when raise_exception then
        rejected := sqlerrm = 'Refusing to clean the current import folder';
    end;
    if not rejected then raise exception 'Active root deletion was allowed'; end if;
    if (select count(*) from storage.objects where name in
         (active||'/1.jpg', active||'/same.gz', other_id::text||'/1.jpg')) <> 3 then
        raise exception 'New imports or unrelated records lost';
    end if;
end;
$$;
rollback;
