-- Isolated replay only. pg_net cannot send these synthetic requests because
-- the transaction always rolls back, including the queue and its config.
begin;
set local lock_timeout='3s';
do $test$
declare
    me uuid:=gen_random_uuid();
    other_id uuid:=gen_random_uuid();
    reply uuid:=gen_random_uuid();
    route uuid:=gen_random_uuid();
    seq bigint:=(extract(epoch from clock_timestamp())*1000000)::bigint-5000000;
    rev text;
    digest text:=repeat('9',64);
    t text;
    role_name text;
    handle uuid;
    stale uuid;
    result record;
begin
    if exists(select from private.push_config) then raise exception 'Use an isolated database'; end if;
    insert into private.push_config(url,secret) values('https://example.invalid/push','test-only');
    foreach role_name in array array['anon','authenticated','service_role'] loop
        if has_table_privilege(role_name,'private.grow_notifications','select,insert,update,delete')
           or has_function_privilege(role_name,'private.queue_grow_notification(uuid,uuid)','execute')
           or has_function_privilege(role_name,'private.grow_report(uuid,uuid)','execute')
           or has_function_privilege(role_name,'private.notify_grow_report()','execute')
           or has_function_privilege(role_name,'api.set_grow_notification(text,uuid,uuid,boolean,bigint)','execute')
               <> (role_name='authenticated')
           or has_function_privilege(role_name,'public.claim_grow_notification(uuid)','execute')
               <> (role_name='service_role')
        then raise exception 'Unexpected notification privileges for %',role_name; end if;
    end loop;
    insert into auth.users(id,email) values(me,me::text||'@example.invalid'),(other_id,other_id::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',me::text,true);
    perform set_config('written.card_selection',private.personality_card_selection(),true);
    insert into public.device_tokens(user_id,token,environment)
         select me,repeat(x,64),'sandbox' from unnest(array['a','b','c','d','e','f']) x;
    insert into public.device_tokens(user_id,token) values(other_id,repeat('0',64));
    insert into public.source_connections(user_id,source) values(me,'chatgpt');
    insert into storage.objects(bucket_id,name,owner_id,version)
        values('library-photos',private.import_storage_root(me)||'/internal-import.json',me::text,'1');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
        values(me,'chatgpt','personality_v4','current','Synthetic',jsonb_build_object('import_id',reply),now());
    set constraints all immediate;

    set local role authenticated;
    if (select armed from api.set_grow_notification(repeat('0',64),route,reply,true,seq))
       or (select armed from api.set_grow_notification(repeat('a',64),route,gen_random_uuid(),true,seq))
    then raise exception 'Armed a foreign device or absent report'; end if;
    -- The return overtakes the first departure. No subscription exists yet.
    perform api.set_grow_notification(repeat('b',64),route,null,false,seq+1);
    if (select armed from api.set_grow_notification(repeat('b',64),route,reply,true,seq))
    then raise exception 'Reordered departure resurrected an alert'; end if;
    foreach t in array array['a','c','e','f'] loop
        if not (select armed from api.set_grow_notification(repeat(t,64),route,reply,true,seq))
        then raise exception 'Could not watch pending upload'; end if;
    end loop;
    reset role;
    -- Do not lose an actual completion just because the worker was busy.
    update private.grow_notifications set departed_at=clock_timestamp()-interval '3 hours'
        where token=repeat('a',64);
    if api.request_personality_analysis(reply) is not true then raise exception 'Missing job'; end if;
    select revision into strict rev from private.personality_jobs where user_id=me;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
        values(me,'chatgpt','personality_result','current',
               jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=clock_timestamp() where user_id=me;
    if exists(select from private.grow_notifications where delivery_id is not null)
    then raise exception 'Sent before publication'; end if;
    if private.publish_personality_claims(me,reply,rev,digest,'[]') is not true
    then raise exception 'Missing sealed report'; end if;
    if (select count(*) from private.grow_notifications where delivery_id is not null)<>4
    then raise exception 'Expected four subscribed devices'; end if;

    select delivery_id into strict handle from private.grow_notifications where token=repeat('a',64);
    if not (select armed from api.set_grow_notification(repeat('a',64),route,reply,true,seq))
       or not exists(select from private.grow_notifications where delivery_id=handle)
    then raise exception 'Lost handle on duplicate subscription'; end if;
    perform set_config('request.jwt.claim.sub','',true);
    set local role service_role;
    select * into strict result from public.claim_grow_notification(handle);
    if (result.user_id,result.token,result.environment,result.route_token)
          is distinct from (me,repeat('a',64),'sandbox'::text,route)
       or exists(select from public.claim_grow_notification(handle))
    then raise exception 'Misrouted or repeated delivery'; end if;
    reset role;
    perform set_config('request.jwt.claim.sub',me::text,true);
    perform api.set_grow_notification(repeat('a',64),route,reply,true,seq+1);
    if exists(select from private.grow_notifications where token=repeat('a',64) and delivery_id is not null)
    then raise exception 'Delivered same revision on reentry'; end if;

    select delivery_id into strict handle from private.grow_notifications where token=repeat('c',64);
    perform api.set_grow_notification(repeat('c',64),route,null,false,seq+1);
    if exists(select from public.claim_grow_notification(handle)) then raise exception 'Return did not cancel'; end if;
    -- Departure happened before the seal, but the subscription arrived after.
    perform api.set_grow_notification(repeat('d',64),route,reply,true,seq);
    select delivery_id into strict handle from private.grow_notifications where token=repeat('d',64);
    if not exists(select from public.claim_grow_notification(handle)) then raise exception 'Lost raced seal'; end if;
    -- An already complete restored profile must never look newly finished.
    perform api.set_grow_notification(repeat('b',64),route,reply,true,
                                     (extract(epoch from clock_timestamp())*1000000)::bigint);
    if exists(select from private.grow_notifications where token=repeat('b',64) and delivery_id is not null)
    then raise exception 'Sent a foreground completion'; end if;
    update private.grow_notifications set queued_at=clock_timestamp()-interval '3 minutes'
     where token=repeat('e',64) returning delivery_id into handle;
    if exists(select from public.claim_grow_notification(handle)) then raise exception 'Stale delivery'; end if;

    select delivery_id into strict stale from private.grow_notifications where token=repeat('f',64);
    update private.personality_claim_reports set selection_version=null where user_id=me;
    if exists(select from public.claim_grow_notification(stale)) then raise exception 'Withdrawn report'; end if;
    update private.personality_claim_reports set selection_version=private.personality_card_selection() where user_id=me;
    insert into public.source_connections(user_id,source) values(me,'chewy');
    if exists(select from public.claim_grow_notification(stale)) then raise exception 'Source edit ignored'; end if;
    if api.request_personality_analysis(reply) is not true then raise exception 'Missing refresh'; end if;
    select revision into strict rev from private.personality_jobs where user_id=me and revision<>rev;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
        values(me,'chatgpt','personality_result','current',
               jsonb_build_object('import_id',reply,'prediction_sha256',digest),now(),clock_timestamp()+interval '1 ms');
    update private.personality_jobs set completed_at=clock_timestamp() where user_id=me;
    if private.publish_personality_claims(me,reply,rev,digest,'[]') is not true
    then raise exception 'Missing refreshed report'; end if;
    select delivery_id into strict handle from private.grow_notifications where token=repeat('a',64);
    if exists(select from public.claim_grow_notification(stale))
       or not exists(select from public.claim_grow_notification(handle))
    then raise exception 'Failed to distinguish revisions'; end if;
    select delivery_id into strict handle from private.grow_notifications where token=repeat('f',64);
    insert into public.device_tokens(user_id,token) values(other_id,repeat('f',64));
    if exists(select from public.claim_grow_notification(handle)) then raise exception 'Shared device'; end if;
    delete from public.device_tokens where user_id=me and token=repeat('f',64);
    if exists(select from private.grow_notifications where token=repeat('f',64))
    then raise exception 'Sign out left a watch'; end if;
    select delivery_id into strict handle from private.grow_notifications where token=repeat('b',64);
    if handle is null then raise exception 'Expected new revision for waiting device'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
        values(me,'chatgpt','personality_v4','current','Replacement',jsonb_build_object('import_id',gen_random_uuid()),
               now(),clock_timestamp()+interval '1 second');
    if exists(select from public.claim_grow_notification(handle)) then raise exception 'Replaced import'; end if;
    delete from public.source_connections where user_id=me and source='chatgpt';
    if exists(select from private.grow_notifications where user_id=me) then raise exception 'Disconnect left a watch'; end if;
end;
$test$;
rollback;
