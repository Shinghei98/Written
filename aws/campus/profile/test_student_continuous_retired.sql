-- In-memory only. Model the retired event in the preceding UTC month.
begin;
set local timezone='UTC';
select set_config('test.old',gen_random_uuid()::text,false);
insert into auth.users(id) values(current_setting('test.old')::uuid);
insert into student_private.campus_profile_dispatch(token_sha,pipeline,enabled_until,remaining)
  values(sha256(convert_to(repeat('a',64),'UTF8')),'campus-us-sol-breadth',date_trunc('month',now())-interval '1 day',0);
insert into student_private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,max_active,launches_left,paused,starts_per_minute)
 select current_setting('test.event')::uuid,enabled_until-interval '2 hours',enabled_until-interval '2 hours',enabled_until,1,0,true,8
 from student_private.campus_profile_dispatch;
insert into student_private.campus_nova_rehearsal(event_id,starts,ends)
 select event_id,opens_at,closes_at from student_private.campus_profile_pool;
insert into student_private.campus_profile_budget(opens_at,closes_at,jobs_left,calls_left,max_photos,max_bytes)
 select opens_at,closes_at,0,0,10000,4294967296 from student_private.campus_profile_pool;
insert into student_private.campus_spend_month(month_start,ceiling,per_student,approval)
 select date_trunc('month',opens_at)::date,2961,423,event_id from student_private.campus_profile_pool;
insert into student_private.campus_spend_lane(month_start,lane,ceiling,unit_max,max_units,student_units,review)
 select month_start,'profile',2961,1,2961,423,gen_random_uuid() from student_private.campus_spend_month;
insert into student_private.campus_spend_ledger(month_start,lane,approval,review,student,subject,attempt,units,reserved)
 select m.month_start,l.lane,m.approval,l.review,sha256(uuid_send(current_setting('test.old')::uuid)),
   sha256(uuid_send(gen_random_uuid())),sha256(uuid_send(gen_random_uuid())),1,1
 from student_private.campus_spend_month m join student_private.campus_spend_lane l using(month_start);
insert into student_private.inference_window(event_id,opens_at,closes_at,committed)
 select event_id,opens_at,closes_at,389097 from student_private.campus_profile_pool;
insert into student_private.inference_usage(lease_hash,ordinal,event_id,model,reserved,settled)
 select sha256(uuid_send(gen_random_uuid())),1,event_id,'sol',5148000,fee
 from student_private.campus_profile_pool cross join unnest(array[90000,80000,70000,60000,50000,39097]) fee;
insert into student_private.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources,anchors_enabled,anchor_jobs_left,
 rehearsal_joined_at,rehearsal_96_joined_at,rehearsal_policy,sol_spent)
 select current_setting('test.old')::uuid,closes_at,1,student_private.nova96_sources(),true,21,
        opens_at,opens_at,'campus-sol-breadth-us-v1',19000 from student_private.campus_profile_pool;
commit;
