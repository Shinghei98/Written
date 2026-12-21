-- Exercise the same preflight, page and report calls as the native client.
-- Synthetic accounts only. No HTTP call or worker invocation. All changes roll back.
begin;
set local lock_timeout = '3s';
do $test$
declare
    owners uuid[] := array[gen_random_uuid(), gen_random_uuid()];
    excluded uuid := gen_random_uuid();
    owner_id uuid;
    capture jsonb;
    post_ids text[] := array['9000000000000000000000491','9000000000000000000000492'];
    user_ids text[] := array['9000000000000000000000493','9000000000000000000000494'];
    ids jsonb;
    k text;
    i int;
begin
    if has_function_privilege('anon', 'public.assert_x_replay_available()', 'execute')
       or has_function_privilege('authenticated', 'public.claim_x_replay_compliance(text,uuid)', 'execute')
       or has_function_privilege('authenticated', 'private.schedule_x_replay_compliance()', 'execute')
       or not has_function_privilege('service_role', 'public.claim_x_replay_compliance(text,uuid)', 'execute')
    then raise exception 'unexpected X RPC permissions'; end if;

    insert into auth.users(id, email)
        select id, id::text || '@example.invalid' from unnest(owners) as t(id);
    insert into auth.users(id, email) values (excluded, excluded::text || '@synthetic.written.invalid');
    update private.x_replay_config set enabled = true, pilot_owner = owners[1],
        compliance_url = 'https://test.supabase.co/functions/v1/x-replay-compliance' where id;

    for i in 1..2 loop
        owner_id := owners[i];
        perform set_config('request.jwt.claim.sub',owner_id::text,true);
        perform set_config('request.jwt.claims',json_build_object('sub',owner_id,'role','authenticated')::text,true);
        capture := jsonb_build_object('runID',gen_random_uuid(),'capturedAt',now(),
                                      'accountID',user_ids[i],'username','fixture');
        set local role authenticated;
        perform public.assert_x_replay_available();
        perform public.ingest_x_replay_entry(jsonb_build_object('capture',capture,'page',jsonb_build_object(
            'endpoint','likes','number',1,'count',1,'body',
            jsonb_build_object('data',jsonb_build_array(jsonb_build_object('id',post_ids[i])))::text)));
        perform public.ingest_x_replay_entry(jsonb_build_object('capture',capture,'report',jsonb_build_object(
            'outcomes','[{"endpoint":"likes","pages":1,"items":1,"reasons":[]},
                         {"endpoint":"following","pages":0,"items":0,"reasons":["fixture"]},
                         {"endpoint":"bookmarks","pages":0,"items":0,"reasons":["fixture"]},
                         {"endpoint":"authored","pages":0,"items":0,"reasons":["fixture"]}]'::jsonb)));
        if (select count(*) from public.x_replay_archives where report is not null) <> 1
           or (select count(*) from public.x_replay_archive_pages) <> 1
           or not exists (select from public.x_replay_archive_pages where user_id = owner_id)
        then raise exception 'X archive isolation or finalization failed'; end if;
        reset role;
    end loop;

    -- No dependency on the original pilot account for ongoing checks.
    update private.x_replay_config set pilot_owner = null where id;
    perform public.assert_x_replay_available();
    update private.x_replay_compliance_jobs set next_check_at = now(), lease_until = null;
    foreach k in array array['users','tweets'] loop
        ids := public.claim_x_replay_compliance(k, gen_random_uuid())->'ids';
        if ids is null or not (ids ?& (case when k = 'tweets' then post_ids else user_ids end))
           or public.claim_x_replay_compliance(k, gen_random_uuid()) is not null
        then raise exception 'missing X IDs or duplicate job lease for %', k; end if;
    end loop;

    update private.x_replay_config set enabled = false where id;
    begin
        perform public.assert_x_replay_available();
        raise exception 'disabled pilot accepted an archive';
    exception when sqlstate 'PT503' then null; end;
    update private.x_replay_config set enabled = true, compliance_url = null where id;
    begin
        perform public.assert_x_replay_available();
        raise exception 'missing cleanup URL accepted an archive';
    exception when sqlstate 'PT503' then null; end;
    update private.x_replay_config set compliance_url = 'https://test.supabase.co/functions/v1/x-replay-compliance' where id;
    perform set_config('request.jwt.claim.sub',excluded::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',excluded,'role','authenticated')::text,true);
    begin
        perform public.assert_x_replay_available();
        raise exception 'excluded account accepted';
    exception when sqlstate 'PT503' then null; end;
end;
$test$;
rollback;
