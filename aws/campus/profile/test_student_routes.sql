-- Disposable PGlite transaction. No live token, task, user, or paid request.
begin;
select set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
select set_config('test.event',gen_random_uuid()::text,true);
insert into auth.users(id) values(auth.uid());
insert into public.source_connections(user_id,source,last_distilled_at,record_count) values(auth.uid(),'amazon',now(),1);
insert into public.distilled_records(user_id,source,data_type,item_id,name,collected_at,distilled_at) values(auth.uid(),'amazon','purchased_product','book','Pottery',now(),now());
insert into student_private.campus_spend_month(month_start,enabled,ceiling,per_student,approval) values(student_private.spend_month(),true,5000000,2000000,gen_random_uuid());
insert into student_private.campus_spend_lane(month_start,lane,enabled,ceiling,unit_max,max_units,student_units,review) values(student_private.spend_month(),'profile',true,5000000,200000,150,45,gen_random_uuid());
insert into student_private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,max_active,launches_left,paused,starts_per_minute,last_ready,last_launch)
 values(current_setting('test.event')::uuid,now()-interval '10 minutes',now()-interval '1 minute',now()+interval '45 minutes',2,8,false,8,now(),now());
insert into student_private.campus_nova_rehearsal(event_id,starts,ends,enabled)
 select event_id,now(),closes_at,true from student_private.campus_profile_pool;
insert into student_private.campus_profile_budget(closes_at,jobs_left,calls_left,max_photos,max_bytes)
 values(now()+interval '1 hour',8,100,40,50000);
insert into student_private.campus_profile_dispatch(token_sha,pipeline,enabled_until,remaining)
 values(sha256(convert_to(repeat('a',64),'UTF8')),'campus-us-sol-breadth',now()+interval '1 hour',50);
set local role anon;
select public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,2);
set local role written_student_job;
select student_private.campus_profile_pool_take(current_setting('test.event')::uuid);
set local role authenticated;
select api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98);
select api.student_request_campus_anchors('amazon','campus-anchors-sol-us-v1');
do $$
begin
  if api.student_campus_anchors_status('amazon')->>'state' is distinct from 'queued'
     or api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',98)->>'state' is distinct from 'active'
     or api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',97)->>'state' is distinct from 'unavailable'
  then raise exception 'Wrong rehearsal route'; end if;
end $$;
set local role written_student_job;
do $$
declare j jsonb:=student_private.campus_profile_pool_take(current_setting('test.event')::uuid);
begin
    if j#>>'{data,owner}' is distinct from current_setting('request.jwt.claim.sub')
       or j#>>'{data,records,0,name}' is distinct from 'Pottery'
       or j#>>'{data,pipeline}' is distinct from 'campus-us-sol-breadth'
    then raise exception 'Unexpected student input'; end if;
    perform set_config('test.ticket',j->>'ticket',true);
end $$;
reset role;
do $$
begin
    if exists(select from private.campus_profile_routes where user_id=auth.uid())
       or exists(select from private.personality_jobs where user_id=auth.uid())
       or exists(select from private.campus_profile_runs where user_id=auth.uid())
       or exists(select from public.distilled_records where user_id=auth.uid() and data_type='personality_result')
    then raise exception 'A pilot route or receipt was changed'; end if;
end $$;
select set_config('test.owner',auth.uid()::text,true);
select set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
insert into auth.users(id) values(auth.uid());
set local role authenticated;
do $$
begin
    if api.student_campus_anchors_status('amazon')->>'state' in ('ready','queued','running')
       or exists(select from public.student_summary_distilled_records)
    then raise exception 'Owner isolation failed'; end if;
end $$;
reset role;
select set_config('request.jwt.claim.sub',current_setting('test.owner'),true);
delete from public.source_connections where user_id=auth.uid();
set local role written_student_job;
do $$
begin
    if student_private.campus_profile_guard(current_setting('test.ticket')::uuid,'current',null)
    then raise exception 'Removed input still usable'; end if;
end $$;
set local role authenticated;
select api.student_campus_anchors_status('amazon');
reset role;
do $$
begin
    if exists(select from student_private.campus_anchors where user_id=auth.uid())
    then raise exception 'Disconnected source not retired'; end if;
end $$;

-- A deliberately empty plan is valid when no claim can be verified.
-- It must publish a receipt only in the student summary and revoke it when
-- evidence disappears, even if the disconnect originates in another client.
select set_config('test.batch',gen_random_uuid()::text,true);
insert into public.source_connections(user_id,source,record_count,last_distilled_at)
   select auth.uid(),s,1,now() from unnest(array['amazon','chatgpt','chewy']) t(s);
insert into storage.objects(bucket_id,name,owner_id,version,metadata)
   values('library-photos',private.import_storage_root(auth.uid())||'/internal-import.json',
          auth.uid()::text,'1',jsonb_build_object('size',141));
insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
   values(auth.uid(),'chatgpt','personality_v4','current','Personality','A fictional account.',
          jsonb_build_object('provider','chatgpt','import_id',current_setting('test.batch')),now()),
         (auth.uid(),'chewy','pet','pet-1','Animal','Dog','{}',now());
update student_private.campus_profile_pool set next_start=null;
set local role authenticated;
select * from api.student_request_campus_anchor_profile(current_setting('test.batch')::uuid,null,
    array['amazon','chatgpt','chewy'],'campus-anchors-sol-us-v1');
set local role written_student_job;
select set_config('test.ticket',student_private.campus_profile_pool_take(current_setting('test.event')::uuid)->>'ticket',true);
reset role;
select set_config('test.payload',jsonb_build_object(
   'sol_units',0,'owner',auth.uid(),'import_id',r.import_id,'revision',r.revision,
   'selection',student_private.personality_card_selection(),'digest',repeat('f',64),'provider','chatgpt',
   'detail_sha256',encode(sha256(convert_to(d.detail,'UTF8')),'hex'),
   'questions','[]'::jsonb,'claims','[]'::jsonb,'withheld','[]'::jsonb,
   'evidence','[]'::jsonb,'aliases','{}'::jsonb,'origin',null)::text,true)
from student_private.campus_profile_runs r join public.summary_distilled_records d using(user_id)
where r.user_id=auth.uid() and d.data_type='personality_v4';
set local role written_student_job;
do $$
begin
    if student_private.campus_profile_complete(current_setting('test.ticket')::uuid,
       current_setting('test.payload')::jsonb) is not true
    then raise exception 'Joint publication rejected'; end if;
end $$;
set local role authenticated;
do $$
declare batch uuid:=current_setting('test.batch')::uuid;
begin
    if not exists(select from public.student_summary_distilled_records where data_type='personality_result')
       or exists(select from public.summary_distilled_records where data_type='personality_result')
       or (select payload->>'ready' from api.student_personality_claim_review(batch)) is distinct from 'true'
       or exists(select from api.personality_claim_review(batch) where payload->>'ready'='true')
    then raise exception 'Publication crossed Memory surfaces'; end if;
end $$;
reset role;
delete from public.source_connections where user_id=auth.uid() and source='amazon';
set local role authenticated;
do $$
begin
    if exists(select from public.student_summary_distilled_records where data_type='personality_result')
       or exists(select from api.student_personality_claim_review(current_setting('test.batch')::uuid)
                  where payload->>'ready'='true')
    then raise exception 'Stale publication remained visible'; end if;
end $$;
reset role;
select set_config('test.root',private.import_storage_root(auth.uid()),true);
set local role authenticated;
select api.student_disconnect_all(auth.uid(),current_setting('test.root'));
reset role;
do $$
begin
    if exists(select from student_private.results where user_id=auth.uid())
       or exists(select from student_private.personality_jobs where user_id=auth.uid())
       or exists(select from student_private.source_scope where user_id=auth.uid())
    then raise exception 'Disconnect left student state'; end if;
end $$;
rollback;
