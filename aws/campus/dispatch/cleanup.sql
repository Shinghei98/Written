-- Operator cleanup AFTER stopping the scheduler, all tasks, verified user
-- sign-out, normal pool drain and removal of the live test archive by its owner.
-- Keep the isolated test schema in place. Only remove this run's synthetic rows.
do $$
declare f text;
begin
    if to_regclass('written_campus.sticker_jobs') is null or to_regclass('private.personality_jobs') is not null
       or exists(select from written_phone.sticker_dispatch_config where enabled_until>now())
       or exists(select from pg_stat_activity where usename in ('written_phone_pet','written_phone_origin'))
       or exists(select from written_phone.pet_art where ticket is not null)
       or exists(select from auth.sessions) or exists(select from storage.objects)
       or (select count(*) from auth.users)<>3
       or (select count(*) from auth.users where raw_app_meta_data->>'written_test'='phone-v1'
            and email ~ '^replay-(owner|other|broker)-[a-f0-9-]{36}@example[.]com$')<>3
    then raise exception 'Expected exact idle replay run'; end if;
    alter role written_phone_pet nologin password null;
    alter role written_phone_origin nologin password null;
    -- Retire only the RPCs installed by this rehearsal. Leave no new public
    -- or authenticated execution grant active after the synthetic test.
    foreach f in array array['written_test_pet_sticker(uuid,text,text)',
        'written_test_import_storage_root(uuid)','written_test_pet_archive_path(uuid,text)',
        'written_test_pet_file(text)','written_test_memory_hometown()',
        'written_test_save_memory_hometown(text,text)','written_test_personality_origin_art(uuid)',
        'written_sticker_dispatch(text)','pet_archive_path(uuid,text)'] loop
        execute format('revoke all on function public.%s from public,anon,authenticated,service_role', f);
    end loop;
    drop policy written_phone_lease on storage.objects;
    drop policy written_replay_put on storage.objects;
    drop policy written_replay_upsert on storage.objects;
    drop policy written_replay_read on storage.objects;
    drop policy written_replay_remove on storage.objects;
    delete from written_phone.sticker_dispatch_config;
    delete from written_phone.pet_art_service;
    delete from written_phone.receipt;
    if to_regclass('written_phone.review_control') is not null then
        delete from written_phone.review_control;
    end if;
    delete from written_phone.origin_art where city='Hong Kong' and country='HK';
    delete from auth.users where raw_app_meta_data->>'written_test'='phone-v1'
      and (id in(select user_id from written_phone.participants) or id in(select user_id from written_phone.broker));
    if exists(select from auth.users) or exists(select from written_phone.participants)
       or exists(select from written_phone.pet_art) or exists(select from written_phone.broker)
    then raise exception 'Unexpected remaining users'; end if;
end $$;
select count(*) remaining from auth.users;
