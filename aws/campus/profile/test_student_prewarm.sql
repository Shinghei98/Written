-- Synthetic student event, using the deployed app, gateway and worker roles.
begin;
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
do $$
declare
    event uuid:=current_setting('test.event')::uuid;
    token text:=repeat('a',64);
    first_deadline timestamptz;
    remaining int;
    usage_before jsonb;
    run uuid;
    job jsonb;
begin
    if has_function_privilege('authenticated','student_private.prewarm_student_pool(uuid)','execute')
       or has_function_privilege('anon','api.student_prewarm_profile()','execute')
       or has_function_privilege('written_student_job','api.student_prewarm_profile()','execute')
    then raise exception 'Unsafe warm request grants'; end if;
    select launches_left into remaining from student_private.campus_profile_pool;
    select to_jsonb(w) into usage_before from student_private.inference_window w;
    set local role anon;
    if public.student_written_profile_pool_dispatch(token,event,0,1)<>0
    then raise exception 'Warmed without a signal'; end if;
    set local role authenticated;
    perform api.student_prewarm_profile();
    reset role;
    if exists(select from student_private.profile_warm_request)
    then raise exception 'Inactive route requested a worker'; end if;
    set local role authenticated;
    perform api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',99);
    perform api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',99);
    reset role;
    if exists(select from student_private.profile_warm_request)
    then raise exception 'Passive route warmed a worker'; end if;
    set local role authenticated;
    perform api.student_prewarm_profile();
    reset role;
    select expires_at into strict first_deadline from student_private.profile_warm_request;
    set local role authenticated;
    perform api.student_prewarm_profile();
    reset role;
    if (select expires_at from student_private.profile_warm_request) is distinct from first_deadline
       or first_deadline>clock_timestamp()+interval '90 seconds'
    then raise exception 'Repeated signals prolonged demand'; end if;
    set local role anon;
    if public.student_written_profile_pool_dispatch(token,event,1,1)<>0
       or public.student_written_profile_pool_dispatch(token,event,0,1)<>0
    then raise exception 'Duplicated active task'; end if;
    reset role;
    perform student_private.prewarm_student_pool(event);
    update student_private.profile_warm_request set expires_at=now()-interval '1 second';
    if public.student_written_profile_pool_dispatch(token,event,0,1)<>0
    then raise exception 'Used expired signal'; end if;
    perform student_private.prewarm_student_pool(event);
    update student_private.campus_profile_pool set paused=true;
    if public.student_written_profile_pool_dispatch(token,event,0,1)<>0
    then raise exception 'Warmed paused pool'; end if;
    update student_private.campus_profile_pool set paused=false;
    perform student_private.prewarm_student_pool(event);
    update student_private.inference_window set ceiling=committed+5147999;
    if public.student_written_profile_pool_dispatch(token,event,0,1)<>0
    then raise exception 'Warmed without inference headroom'; end if;
    update student_private.inference_window set ceiling=(usage_before->>'ceiling')::int;
    perform student_private.prewarm_student_pool(event);
    update student_private.campus_profile_pool
       set launches_left=(select jobs_left+1 from student_private.campus_profile_budget);
    if public.student_written_profile_pool_dispatch(token,event,0,1)<>0
       or student_private.prewarm_student_pool(event)
    then raise exception 'Used protected job credits for prewarming'; end if;
    update student_private.campus_profile_pool set launches_left=remaining;
    set local role authenticated;
    perform api.student_prewarm_profile();
    set local role anon;
    if public.student_written_profile_pool_dispatch(token,event,0,1)<>1
       or public.student_written_profile_pool_dispatch(token,event,0,1)<>0
    then raise exception 'Expected exactly one warm launch'; end if;
    reset role;
    if exists(select from student_private.profile_warm_request)
       or exists(select from student_private.campus_profile_pool
                     where last_ready is not null or launches_left<>remaining-1)
       or student_private.prewarm_student_pool(event)
    then raise exception 'Incorrect readiness, cooldown or accounting'; end if;
    set local role written_student_job;
    if student_private.campus_profile_pool_take(event) is distinct from '{}'::jsonb
    then raise exception 'Empty warm worker did not wait'; end if;
    reset role;
    if (select to_jsonb(w) from student_private.inference_window w) is distinct from usage_before
       or (select last_ready from student_private.campus_profile_pool) is null
    then raise exception 'Warm poll spent money or missed readiness'; end if;
    insert into public.source_connections(user_id,source,last_distilled_at,record_count)
      values(auth.uid(),'amazon',now(),1)
      on conflict(user_id,source) do update set last_distilled_at=excluded.last_distilled_at;
    insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
      values(auth.uid(),'amazon','purchased_product','book','Pottery','','{}',now());
    set local role authenticated;
    run:=(api.student_request_campus_anchors('amazon','campus-anchors-sol-us-v1')->>'run_id')::uuid;
    set local role written_student_job;
    job:=student_private.campus_profile_pool_take(event);
    if run is null or job#>>'{data,import}' is distinct from run::text
    then raise exception 'Worker missed arriving job'; end if;
end $$;
rollback;
