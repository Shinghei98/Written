-- Existing import -> accepted disconnect -> reconnect with identical filenames
-- before the worker gets a chance to erase anything. Everything rolls back.
begin;
do $$
declare
    me uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
begin
    insert into auth.users(id,email) values
        (me,me::text||'@example.invalid'),(other_id,other_id::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values
        (me,'user'),(me,'photos'),(me,'chatgpt'),(other_id,'photos');
    insert into storage.objects(bucket_id,name,owner_id,version) values
        ('library-photos',me::text||'/internal-import.json',me::text,'old'),
        ('library-photos',me::text||'/manifest.json',me::text,'old'),
        ('raw-source-archives',me::text||'/same.gz',me::text,'old'),
        ('library-photos',other_id::text||'/manifest.json',other_id::text,'other');
    perform set_config('request.jwt.claim.sub',me::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',me)::text,true);
    perform set_config('request.headers','{}',true);
    perform set_config('written_test.other',other_id::text,true);
    if has_function_privilege('anon','api.disconnect_all(uuid,text)','execute')
       or has_function_privilege('authenticated','private.disconnect_all(uuid)','execute')
       or has_table_privilege('authenticated','private.import_cleanup_jobs','select') then
        raise exception 'Reset permissions are too broad';
    end if;
end;
$$;
set local role authenticated;
do $$
declare
    me uuid := auth.uid();
    other_id uuid := current_setting('written_test.other')::uuid;
    active text;
begin
    if api.import_storage_root(me) <> me::text then raise exception 'Legacy folder changed'; end if;
    begin
        perform api.disconnect_all(other_id,other_id::text);
        raise exception 'Cross-account reset was allowed';
    exception when insufficient_privilege then null;
    end;
    active := api.disconnect_all(me,me::text);
    if active = me::text or active <> api.import_storage_root(me) then raise exception 'Folder did not rotate'; end if;
    if exists (select from public.source_connections where user_id=me and source='chatgpt')
       or api.favourite_personality_question(gen_random_uuid(),'Q'||repeat('a',24)) is distinct from false then
        raise exception 'Disconnected source still accepts delayed Favourite swipes';
    end if;
    perform set_config('written_test.active',active,true);

    begin
        perform public.append_source_records('photos','[]');
        raise exception 'Late legacy summary accepted';
    exception when sqlstate 'PT409' then null;
    end;
    begin
        insert into public.health_signals(user_id,chronotype_label) values (me,'Morning person');
        raise exception 'Late health signal accepted';
    exception when sqlstate 'PT409' then null;
    end;
    begin
        insert into public.health_sports(user_id,sport) values (me,'Running');
        raise exception 'Late health sport accepted';
    exception when sqlstate 'PT409' then null;
    end;
    begin
        insert into storage.objects(bucket_id,name,owner_id,version)
        values ('raw-source-archives',me::text||'/late.gz',me::text,'late');
        raise exception 'Late upload accepted';
    exception when insufficient_privilege then null;
    end;
    perform set_config('request.headers',json_build_object('x-written-import-root',active)::text,true);
    perform public.append_source_records('photos','[]');
    insert into public.health_signals(user_id,chronotype_label) values (me,'Morning person');
    insert into public.health_sports(user_id,sport) values (me,'Running');
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('raw-source-archives',active||'/same.gz',me::text,'new');
end;
$$;
reset role;
do $$
declare
    me uuid := auth.uid();
    active text := current_setting('written_test.active');
begin
    if not exists (select from private.import_cleanup_jobs where user_id=me and retired_root=me::text)
       or exists (select from private.current_import_objects where name like me::text||'/%' and version='old')
       or not exists (select from storage.objects where name=me::text||'/manifest.json') then
        raise exception 'Retired folder must be invisible and queued for deferred cleanup';
    end if;
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('library-photos',active||'/manifest.json',me::text,'new');
    if private.profile_test_upload_allowed(active||'/manifest.json') then
        raise exception 'Retired marker still authorized a new photo upload';
    end if;
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('library-photos',active||'/internal-import.json',me::text,'new');
    if private.profile_test_upload_allowed(me::text||'/internal-import.json') then
        raise exception 'Late marker was accepted';
    end if;
end;
$$;
set local role authenticated;
select api.disconnect_all(auth.uid(),auth.uid()::text);
reset role;
do $$
declare
    me uuid := auth.uid();
    other_id uuid := current_setting('written_test.other')::uuid;
    active text := current_setting('written_test.active');
    later text;
begin
    if (select count(*) from private.current_import_objects where name like me::text||'/%' and version='new') <> 3
       or not exists (select from public.source_connections where user_id=me and source='photos')
       or not exists (select from public.health_signals where user_id=me)
       or not exists (select from public.health_sports where user_id=me)
       or (select count(*) from private.import_cleanup_jobs where user_id=me) <> 1 then
        raise exception 'Retry erased the reconnect';
    end if;
    later := api.disconnect_all(me,active);
    if later = active or api.disconnect_all(me,me::text) <> later
       or (select count(*) from private.import_cleanup_jobs where user_id=me) <> 2
       or not exists (select from public.source_connections where user_id=me and source='user')
       or not exists (select from public.source_connections where user_id=other_id and source='photos')
       or not exists (select from private.current_import_objects where name=other_id::text||'/manifest.json')
       or exists (select from private.import_cleanup_jobs where user_id=other_id) then
        raise exception 'Repeated rotation or account isolation failed';
    end if;
end;
$$;
rollback;
