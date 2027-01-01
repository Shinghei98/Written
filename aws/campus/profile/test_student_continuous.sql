-- Only in the disposable in-memory overlay. One old and one new student.
begin;
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',99)->>'state'<>'unavailable'
    then raise exception 'Enrollment without dispatch'; end if;
end $$;
set local role anon;
do $$ declare event uuid:=current_setting('test.event')::uuid;
begin
    begin
        perform public.student_written_profile_pool_dispatch(repeat('b',64),event,0,1);
        raise exception 'Wrong dispatch token accepted';
    exception when insufficient_privilege then null; end;
    if public.student_written_profile_pool_dispatch(repeat('a',64),event,0,1)<>0
    then raise exception 'Idle launch'; end if;
end $$;
reset role;
update student_private.campus_profile_routes set paused=true;
set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',99)->>'state'<>'unavailable'
    then raise exception 'Paused opt-in restored'; end if;
end $$;
reset role;
update student_private.campus_profile_routes set paused=false;
set local role authenticated;
do $$ begin
    if api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',99)->>'state'<>'needs_consent'
       or api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98)->>'state'<>'active'
       or api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',99)->>'state'<>'active'
    then raise exception 'Returning opt-in rejected'; end if;
end $$;
reset role;
do $$ begin
    if not exists(select from student_private.campus_profile_routes where user_id=auth.uid()
         and anchor_jobs_left=21 and jobs_left=1 and sol_spent=19000 and expires_at='infinity')
       or not exists(select from student_private.campus_profile_pool where launches_left=174 and last_ready is null)
    then raise exception 'Enrollment reset historical counters or fabricated readiness'; end if;
end $$;
select set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
insert into auth.users(id) values(auth.uid());
insert into public.source_connections(user_id,source,last_distilled_at,record_count)
    values(auth.uid(),'amazon',now(),1);
insert into public.distilled_records(user_id,source,data_type,item_id,name,collected_at,distilled_at)
    values(auth.uid(),'amazon','purchased_product','book','Pottery',now(),now());
set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',97)->>'state'<>'unavailable'
       or api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',null)->>'state'<>'unavailable'
       or api.student_join_campus_rehearsal('other',99)->>'state'<>'unavailable'
       or api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',99)->>'state'<>'needs_consent'
       or api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',99)->>'state'<>'active'
       or api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',98)->>'state'<>'active'
    then raise exception 'Build or policy mismatch'; end if;
end $$;
reset role;
update student_private.campus_profile_dispatch set last_tick=now()-interval '4 minutes';
set local role authenticated;
do $$ begin
    if api.student_request_campus_anchors('amazon','campus-anchors-sol-us-v1')->>'state'<>'unavailable'
    then raise exception 'Stale tick admitted source'; end if;
end $$;
set local role anon;
select public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,1);
set local role authenticated;
do $$ begin
    if api.student_request_campus_anchors('amazon','campus-anchors-sol-us-v1')->>'state'<>'queued'
    then raise exception 'No cold admission'; end if;
end $$;
set local role anon;
do $$ declare event uuid:=current_setting('test.event')::uuid;
begin
    if public.student_written_profile_pool_dispatch(repeat('a',64),event,1,1)<>0
       or public.student_written_profile_pool_dispatch(repeat('a',64),event,0,1)<>1
       or public.student_written_profile_pool_dispatch(repeat('a',64),event,0,1)<>0
    then raise exception 'Expected one demand launch'; end if;
end $$;
set local role written_student_job;
select set_config('test.ticket',student_private.campus_profile_pool_take(current_setting('test.event')::uuid)->>'ticket',true);
do $$ declare k uuid:=current_setting('test.ticket')::uuid;
begin
    if k is null or not student_private.campus_sol_reserve(k,50000)
       or student_private.campus_sol_reserve(k,50000)
    then raise exception 'Missing or duplicated source reservation'; end if;
end $$;
reset role;
do $$ begin
    if (select committed from student_private.inference_window)<>389097+5148000
       or not exists(select from student_private.campus_anchors where ticket=current_setting('test.ticket')::uuid
                     and calls=1 and valid_until=granted_at+interval '2 hours' and expires<valid_until)
       or (select count(*) from student_private.campus_spend_ledger where month_start=student_private.spend_month())<>2
    then raise exception 'Lease or reservation not carried forward'; end if;
end $$;
set local role written_student_job;
do $$ declare k uuid:=current_setting('test.ticket')::uuid;
begin
    if not student_private.campus_profile_guard(k,'sol_cost:1',40000)
       or student_private.campus_profile_guard(k,'sol_cost:1',40000)
    then raise exception 'Bad settlement after rollover'; end if;
end $$;
reset role;
select set_config('test.run',run_id::text,true),set_config('test.rev',revision,true),
       set_config('test.payload',jsonb_build_object(
           'sol_units',40000,'keys',jsonb_build_object('1',repeat('c',64)),
           'record',jsonb_build_object('owner',auth.uid(),'run',run_id,'revision',revision,'policy','breadth-v1'),
           'deck',jsonb_build_object('version',1,'source',source,'revision',revision,'ticket',run_id,
                'limit',3,'root',1,'nodes','[{"id":1,"question":"Have you made pottery?",
                    "next":{"yes":0,"no":0,"skip":0,"favourite":0}}]'::jsonb))::text,true)
  from student_private.campus_anchors where ticket=current_setting('test.ticket')::uuid;
set local role written_student_job;
do $$ begin
    if student_private.campus_profile_complete(current_setting('test.ticket')::uuid,
       current_setting('test.payload')::jsonb) is not true
    then raise exception 'Source did not publish'; end if;
end $$;
reset role;
-- An unanswered source is never extended or committed late.
savepoint expired;
update student_private.campus_anchors set granted_at=granted_at-interval '3 hours',
    valid_until=valid_until-interval '3 hours';
set local role authenticated;
do $$ begin
    if api.student_commit_campus_sol_deck(current_setting('test.run')::uuid,
       current_setting('test.rev'),array['yes'])->>'state' is distinct from 'denied'
    then raise exception 'Expired answer accepted'; end if;
end $$;
rollback to expired;
set local role authenticated;
do $$ begin
    if api.student_commit_campus_sol_deck(current_setting('test.run')::uuid,
       current_setting('test.rev'),array['yes'])->>'state' is distinct from 'complete'
    then raise exception 'Source answer missing'; end if;
end $$;
reset role;
-- Simulate an old receipt, then a new receipt after a three-hour break.
savepoint old_event;
update student_private.campus_anchors set granted_at=r.starts,valid_until=r.retired_cutoff
    from student_private.campus_nova_rehearsal r;
do $$ begin
    if student_private.sol_prefix(auth.uid(),'combined',null)<>'[]'
    then raise exception 'Extended retired consent'; end if;
end $$;
rollback to old_event;
update student_private.campus_anchors set granted_at=granted_at-interval '3 hours',
    valid_until=valid_until-interval '3 hours';
do $$ begin
    if student_private.sol_prefix(auth.uid(),'chewy',null)#>>'{0,path,0}' is distinct from 'yes'
       or student_private.sol_prefix(auth.uid(),'health',null)<>'[]'
       or student_private.campus_profile_guard(current_setting('test.ticket')::uuid,'current')
       or exists(select from student_private.campus_anchors where valid_until>now())
    then raise exception 'Late context violated scope or ticket expiry'; end if;
end $$;
savepoint disconnected;
delete from public.source_connections where user_id=auth.uid() and source='amazon';
do $$ begin
    if student_private.sol_prefix(auth.uid(),'combined',null)<>'[]'
    then raise exception 'Disconnected receipt survived'; end if;
end $$;
rollback to disconnected;
-- The profile must be able to start cold too. Simulate a worker exiting.
update student_private.campus_profile_pool set last_launch=null,last_ready=null,next_start=null;
select set_config('test.batch',gen_random_uuid()::text,true);
insert into public.source_connections(user_id,source,record_count,last_distilled_at)
    select auth.uid(),s,1,now() from unnest(array['chatgpt','chewy']) t(s);
insert into storage.objects(bucket_id,name,owner_id,version,metadata)
    values('library-photos',private.import_storage_root(auth.uid())||'/internal-import.json',
           auth.uid()::text,'1',jsonb_build_object('size',141));
insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
    values(auth.uid(),'chatgpt','personality_v4','current','Personality','A fictional account.',
           jsonb_build_object('provider','chatgpt','import_id',current_setting('test.batch')),now()),
          (auth.uid(),'chewy','pet','pet-1','Animal','Dog','{}',now());
set local role authenticated;
select * from api.student_request_campus_anchor_profile(current_setting('test.batch')::uuid,null,
    array['amazon','chatgpt','chewy'],'campus-anchors-sol-us-v1');
reset role;
do $$ begin
    if not exists(select from student_private.campus_profile_runs where state='queued'
        and anchor_ids=array[current_setting('test.run')::uuid]
        and authorized_until between now()+interval '1 hour' and clock_timestamp()+interval '2 hours')
    then raise exception 'No cold Personality admission'; end if;
end $$;
savepoint low;
-- One microdollar below the Sol hold. Existing credit is never replenished.
update student_private.inference_window set ceiling=committed+5147999;
set local role anon;
do $$ begin
    if public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,1)<>0
    then raise exception 'Launched without headroom'; end if;
end $$;
set local role authenticated;
do $$ begin
    if api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',99)->>'state'<>'unavailable'
    then raise exception 'Budget exhausted enrollment'; end if;
end $$;
rollback to low;
set local role anon;
do $$ begin
    if public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,1)<>1
    then raise exception 'No Personality launch'; end if;
end $$;
set local role written_student_job;
do $$ declare job jsonb:=student_private.campus_profile_pool_take(current_setting('test.event')::uuid);
begin
    if job#>>'{data,sol_history,0,path,0}' is distinct from 'yes'
    then raise exception 'Joint job lost the settled answer'; end if;
    perform set_config('test.joint',job->>'ticket',true);
end $$;
reset role;
do $$ begin
    if not exists(select from student_private.campus_profile_runs where ticket=current_setting('test.joint')::uuid
         and state='running' and calls=0 and expires<authorized_until)
       or (select committed from student_private.inference_window)<>389097+40000
       or (select count(*) from student_private.campus_spend_ledger where month_start=student_private.spend_month())<>3
    then raise exception 'Cold worker restart or cap failed'; end if;
end $$;
rollback;
