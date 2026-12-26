-- Run as the migration owner. The fixtures and failure trigger roll back.
begin;
set local lock_timeout = '3s';

do $$
declare
    owner_id uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    batch uuid := gen_random_uuid();
    question text := 'Q'||repeat('1',24);
    concept text := 'C'||repeat('1',32);
    fixture_owner uuid;
    run_id uuid;
begin
    insert into auth.users(id,email) values
        (owner_id,owner_id::text||'@example.invalid'),(other_id,other_id::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values
        (owner_id,'user'),(owner_id,'chatgpt'),(owner_id,'steam'),
        (other_id,'chatgpt'),(other_id,'twitch');
    insert into public.distilled_records(user_id,source,data_type,item_id,collected_at) values
        (owner_id,'user','profile','synthetic',now()),(owner_id,'chatgpt','profile','synthetic',now()),
        (other_id,'chatgpt','profile','synthetic',now());
    insert into public.health_signals(user_id,chronotype_label) values
        (owner_id,'Morning person'),(other_id,'Morning person');
    insert into public.health_sports(user_id,sport) values (owner_id,'Running'),(other_id,'Running');
    insert into private.personality_response_history(user_id,import_id,question_id,concept_key,response)
        values (owner_id,batch,question,concept,'yes'),(other_id,batch,question,concept,'no');

    -- Incomplete replay archives, including X and Twitch before a connection exists.
    insert into public.x_replay_archives(user_id,run_id,captured_at,account_id,username) values
        (owner_id,batch,now(),'123','synthetic'),(other_id,batch,now(),'456','synthetic_other');
    insert into public.x_replay_archive_pages(user_id,run_id,endpoint,page_number,item_count,raw_body,x_post_ids,x_user_ids)
        values (owner_id,batch,'likes',1,0,'{}','{}','{}'),(other_id,batch,'likes',1,0,'{}','{}','{}');
    insert into public.steam_replay_archives(user_id,run_id) values (owner_id,batch),(other_id,batch);
    insert into public.steam_replay_archive_pages(user_id,run_id,endpoint,page_number,raw_body,http_status)
        values (owner_id,batch,'owned_games',1,'{}',200),(other_id,batch,'owned_games',1,'{}',200);
    insert into public.twitch_replay_archives(user_id,run_id) values (owner_id,batch),(other_id,batch);
    insert into public.twitch_replay_archive_pages(user_id,run_id,endpoint,page_number,raw_body)
        values (owner_id,batch,'users',1,'{}'),(other_id,batch,'users',1,'{}');

    -- Seed the vault for both users so the contract covers forget_distillation.
    foreach fixture_owner in array array[owner_id,other_id] loop
        insert into semantic_private.ingestion_runs(user_id,source_code,connector_version,input_hash,status)
        values (fixture_owner,'apple_music','contract-0541','contract-0541','running') returning id into run_id;
        insert into semantic_private.observations(user_id,ingestion_run_id,source_code,data_type,observation_kind,
            action_type,source_item_hmac,record_fingerprint,payload_schema_version,normalized_payload,privacy_class)
        values (fixture_owner,run_id,'apple_music','library_song','catalog_entity','library_song',
            repeat('a',64),repeat('b',64),'synthetic-v0.3.1','{}','public_catalog');
    end loop;

    perform set_config('written_test.owner',owner_id::text,true);
    perform set_config('written_test.other',other_id::text,true);
    perform set_config('written_test.other_generation',(
        select generation::text from private.personality_source_generations
        where user_id=other_id and source='@feedback'),true);
    perform set_config('written_test.consent',clock_timestamp()::text,true);
    perform set_config('request.jwt.claim.sub',owner_id::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',owner_id)::text,true);
end;
$$;

create function pg_temp.fail_disconnect_health_delete()
returns trigger language plpgsql set search_path = pg_catalog as $$
begin
    -- Health is erased last. Confirm the earlier public deletes ran before
    -- rejecting this real row deletion.
    if exists (select from public.source_connections where user_id=old.user_id and source<>'user')
       or exists (select from public.health_signals where user_id=old.user_id)
    then raise exception 'Earlier disconnect steps did not run before fixture error'; end if;
    raise exception 'Synthetic health deletion failure' using errcode = '23514';
end;
$$;

create trigger fail_disconnect_health_delete before delete on public.health_sports
    for each row when (old.user_id = current_setting('written_test.owner')::uuid)
    execute function pg_temp.fail_disconnect_health_delete();

set local role authenticated;
do $$
declare
    owner_id uuid := auth.uid();
    other_id uuid := current_setting('written_test.other')::uuid;
begin
    begin
        perform api.disconnect_all(other_id);
        raise exception 'Disconnect accepted another account';
    exception when insufficient_privilege then null;
    end;
    begin
        perform api.disconnect_all(null);
        raise exception 'Disconnect accepted a missing expected account';
    exception when insufficient_privilege then null;
    end;
    perform set_config('request.jwt.claim.sub','',true);
    perform set_config('request.jwt.claims','{}',true);
    begin
        perform api.disconnect_all(owner_id);
        raise exception 'Disconnect accepted a missing signed-in account';
    exception when insufficient_privilege then null;
    end;
    perform set_config('request.jwt.claim.sub',owner_id::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',owner_id)::text,true);

    begin
        perform api.disconnect_all(owner_id);
        raise exception 'Disconnect skipped the failing fixture';
    exception when check_violation then
        if sqlerrm <> 'Synthetic health deletion failure' then raise; end if;
    end;
end;
$$;
reset role;

do $$
declare
    owner_id uuid := current_setting('written_test.owner')::uuid;
begin
    if (select count(*) from public.source_connections where user_id=owner_id) <> 3
       or (select count(*) from public.distilled_records where user_id=owner_id) <> 2
       or not exists (select from public.health_signals where user_id=owner_id)
       or not exists (select from public.health_sports where user_id=owner_id)
       or not exists (select from private.personality_response_history where user_id=owner_id)
       or not exists (select from public.x_replay_archive_pages where user_id=owner_id)
       or not exists (select from public.steam_replay_archive_pages where user_id=owner_id)
       or not exists (select from public.twitch_replay_archive_pages where user_id=owner_id)
       or not exists (select from semantic_private.observations where user_id=owner_id and lifecycle_state<>'deleted')
       or exists (select from private.x_replay_invalidations where kind='owner' and subject_id=owner_id::text)
       or exists (select from private.steam_replay_disconnects where user_id=owner_id)
       or exists (select from private.twitch_replay_disconnects where user_id=owner_id)
    then raise exception 'Failed disconnect left a partial change'; end if;

    if has_function_privilege('anon','api.disconnect_all(uuid)','execute')
       or has_function_privilege('service_role','api.disconnect_all(uuid)','execute')
       or (select prosecdef from pg_proc where oid='api.disconnect_all(uuid)'::regprocedure)
    then raise exception 'Disconnect has excessive database privileges'; end if;
end;
$$;

drop trigger fail_disconnect_health_delete on public.health_sports;

set local role authenticated;
select api.disconnect_all(auth.uid());
reset role;

do $$
declare
    owner_id uuid := current_setting('written_test.owner')::uuid;
    other_id uuid := current_setting('written_test.other')::uuid;
    previous_consent timestamptz := current_setting('written_test.consent')::timestamptz;
begin
    if exists (select from public.source_connections where user_id=owner_id and source<>'user')
       or exists (select from public.distilled_records where user_id=owner_id and source<>'user')
       or exists (select from public.health_signals where user_id=owner_id)
       or exists (select from public.health_sports where user_id=owner_id)
       or exists (select from private.personality_response_history where user_id=owner_id)
       or exists (select from public.x_replay_archives where user_id=owner_id)
       or exists (select from public.x_replay_archive_pages where user_id=owner_id)
       or exists (select from public.steam_replay_archives where user_id=owner_id)
       or exists (select from public.steam_replay_archive_pages where user_id=owner_id)
       or exists (select from public.twitch_replay_archives where user_id=owner_id)
       or exists (select from public.twitch_replay_archive_pages where user_id=owner_id)
       or not exists (select from semantic_private.observations where user_id=owner_id and lifecycle_state='deleted')
    then raise exception 'Disconnect left imported material behind'; end if;

    if not exists (select from public.source_connections where user_id=owner_id and source='user')
       or not exists (select from public.distilled_records where user_id=owner_id and source='user')
       or (select count(*) from public.source_connections where user_id=other_id) <> 2
       or not exists (select from public.distilled_records where user_id=other_id)
       or not exists (select from public.health_signals where user_id=other_id)
       or not exists (select from public.health_sports where user_id=other_id)
       or not exists (select from private.personality_response_history where user_id=other_id)
       or not exists (select from private.personality_source_generations where user_id=other_id and source='@feedback'
                      and generation::text=current_setting('written_test.other_generation'))
       or not exists (select from public.x_replay_archive_pages where user_id=other_id)
       or not exists (select from public.steam_replay_archive_pages where user_id=other_id)
       or not exists (select from public.twitch_replay_archive_pages where user_id=other_id)
       or not exists (select from semantic_private.observations where user_id=other_id and lifecycle_state<>'deleted')
    then raise exception 'Disconnect touched retained records'; end if;

    if not exists (select from private.x_replay_invalidations where kind='owner' and subject_id=owner_id::text
                   and invalidated_at>=previous_consent)
       or exists (select from private.x_replay_invalidations where kind='owner' and subject_id=other_id::text)
       or exists (select from private.steam_replay_disconnects where user_id=other_id)
       or exists (select from private.twitch_replay_disconnects where user_id=other_id)
    then raise exception 'Disconnect set the wrong upload fences'; end if;
    begin
        perform public.begin_steam_replay_archive(owner_id,gen_random_uuid(),previous_consent);
        raise exception 'Disconnect accepted stale Steam consent';
    exception when sqlstate 'PT409' then null;
    end;
    begin
        perform public.begin_twitch_replay_archive(owner_id,gen_random_uuid(),previous_consent);
        raise exception 'Disconnect accepted stale Twitch consent';
    exception when sqlstate 'PT409' then null;
    end;
end;
$$;

-- An already-disconnected account can repeat the operation without losing its
-- manual profile or creating a second semantic state revision.
do $$
declare
    owner_id uuid := auth.uid();
    previous_revision bigint;
begin
    select revision into strict previous_revision from semantic_private.user_state_versions where user_id=owner_id;
    perform set_config('written_test.revision',previous_revision::text,true);
end;
$$;
set local role authenticated;
select api.disconnect_all(auth.uid());
reset role;
do $$
declare
    owner_id uuid := auth.uid();
begin
    if not exists (select from semantic_private.user_state_versions where user_id=owner_id
                   and revision=current_setting('written_test.revision')::bigint)
       or not exists (select from public.source_connections where user_id=owner_id and source='user')
       or not exists (select from public.distilled_records where user_id=owner_id and source='user')
    then raise exception 'Disconnect retry changed retained state'; end if;
end;
$$;

rollback;
