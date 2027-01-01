-- OFFLINE ONLY. Run after testStudentOverlay against a fresh in-memory PGlite fixture.
-- No real accounts, images, cloud, keys, models or granted privileges. Tests storage
-- policy and broker metadata, not network or the contents of actual JPEGs.
-- Student Personality stage using two ordinary accounts and two active leases.
begin;
select set_config('test.event',gen_random_uuid()::text,true);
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
reset role;

do $$
declare k integer; me uuid; batch uuid;
begin
  for k in 1..2 loop
    me:=gen_random_uuid();
    batch:=gen_random_uuid();
    perform set_config('test.owner'||k,me::text,true);
    perform set_config('test.filename'||k,replace(gen_random_uuid()::text,'-','')||'.jpg',true);
    perform set_config('test.batch'||k,batch::text,true);
    insert into auth.users(id,email) values(me,me::text||'@example.invalid');
    if exists(select from private.collaborators where user_id=me) then raise exception 'Unexpected member'; end if;
    if not private.profile_test_eligible(me) then raise exception 'Account % ineligible',k; end if;
    insert into public.source_connections(user_id,source,record_count,last_distilled_at)
       select me,s,1,now() from unnest(array['photos','chatgpt']) t(s);
    insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
      values(me,'chatgpt','personality_v4','current','Personality','A fictional account.',
             jsonb_build_object('provider','chatgpt','import_id',batch),now()),
            (me,'photos','photo_summary','library','Library','An image.','{}',now());
  end loop;
end $$;
set local role authenticated;
select current_role;
do $$
declare k integer; me text; other text; f text; s uuid; batch uuid; result text;
begin
  for k in 1..2 loop
    me:=current_setting('test.owner'||k);
    other:=current_setting('test.owner'||(3-k));
    f:=current_setting('test.filename'||k);
    s:=gen_random_uuid();
    batch:=current_setting('test.batch'||k)::uuid;
    perform set_config('request.jwt.claim.sub',me,true);
    perform api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98);
    if api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',98)->>'state' is distinct from 'active'
      then raise exception 'Student % cannot join',k; end if;
    begin
      insert into storage.objects(bucket_id,name,owner_id,version,metadata)
        values('library-photos',me||'/'||f,me,'1',jsonb_build_object('size',33555));
      raise exception 'Unenrolled upload allowed';
    exception when insufficient_privilege then null;
    end;
    insert into storage.objects(bucket_id,name,owner_id,version,metadata)
      values('library-photos',me||'/internal-import.json',me,'1',jsonb_build_object('size',141));
    insert into storage.objects(bucket_id,name,owner_id,version,metadata)
      values('library-photos',me||'/'||f,me,'1',jsonb_build_object('size',33555)),
            ('library-photos',me||'/manifest.json',me,'1',jsonb_build_object('size',97));
    update storage.objects set version='2' where name=me||'/'||f;
    if not found then raise exception 'Cannot update own image'; end if;
    begin
      insert into storage.objects(bucket_id,name,owner_id,version,metadata)
        values('library-photos',other||'/'||f,me,'1',jsonb_build_object('size',33555));
      raise exception 'Cross-owner write allowed';
    exception when insufficient_privilege then null;
    end;
    if not api.student_stage_personality_photo_page(batch,s,0,
       jsonb_build_array(jsonb_build_object('file',f,'id','test')))
       then raise exception 'Student % stage refused',k; end if;
    select state into result from api.student_request_campus_anchor_profile(batch,
      jsonb_build_object('visibility','visible-only-v1','selection','visible-library-v1','snapshot_id',s,'count',1,'page_count',1),
      array['chatgpt','photos'],'campus-anchors-sol-us-v1');
    if result is distinct from 'queued' then raise exception 'Student % request %',k,result; end if;
  end loop;
end $$;
reset role;
select count(*) as runs, (select count(*) from student_private.personality_photo_items) as frozen from student_private.campus_profile_runs;
set local role authenticated;
do $$
declare k integer; me text; other text;
begin
  for k in 1..2 loop
    me:=current_setting('test.owner'||k);
    other:=current_setting('test.owner'||(3-k));
    perform set_config('request.jwt.claim.sub',me,true);
    if (select count(*) from storage.objects where bucket_id='library-photos') <> 3
       or exists(select from storage.objects where bucket_id='library-photos' and owner_id<>me)
    then raise exception 'Unexpected storage read set'; end if;
    update storage.objects set version='3' where name like other||'/%';
    if found then raise exception 'Cross-owner update allowed'; end if;
    if api.student_stage_personality_photo_page(current_setting('test.batch'||(3-k))::uuid,
          gen_random_uuid(),0,jsonb_build_array(jsonb_build_object('file',current_setting('test.filename'||(3-k)))))
    then raise exception 'Cross-owner commit'; end if;
    begin
      perform public.student_profile_archive_path(gen_random_uuid(),current_setting('test.filename'||k));
      raise exception 'Authenticated access to archive broker';
    exception when insufficient_privilege then null;
    end;
  end loop;
end $$;
reset role;
select set_config('request.jwt.claim.sub','',true);
do $$
declare k integer; job jsonb; me text; other text; f text; path jsonb; ticket uuid; owner_no int;
begin
  for k in 1..2 loop
    update student_private.campus_profile_pool set next_start=null;
    set local role written_student_job;
    job:=student_private.campus_profile_pool_take(current_setting('test.event')::uuid);
    ticket:=(job->>'ticket')::uuid;
    me:=job#>>'{data,owner}';
    if ticket is null or me is null then raise exception 'No ticket % %',k,job->>'state'; end if;
    owner_no:=case me when current_setting('test.owner1') then 1 when current_setting('test.owner2') then 2 end;
    if owner_no is null or nullif(current_setting('test.ticket'||owner_no,true),'') is not null then raise exception 'Wrong lease owner'; end if;
    perform set_config('test.ticket'||owner_no,ticket::text,true);
    other:=current_setting('test.filename'||(3-owner_no));
    f:=current_setting('test.filename'||owner_no);
    set local role service_role;
    path:=public.student_profile_archive_path(ticket,f);
    if path->>'path' is distinct from me||'/'||f or path->>'version' is distinct from '2'
       or path->>'bytes' is distinct from '33555'
       or public.student_profile_archive_path(ticket,other) is not null
       or public.student_profile_archive_path(ticket,'../'||f) is not null
       or public.student_profile_archive_path(gen_random_uuid(),f) is not null
    then raise exception 'Broker misrouted ticket %',k; end if;
    reset role;
  end loop;
end $$;
select count(*) as leased, (select count(*) from student_private.personality_photo_items) as frozen from student_private.campus_profile_runs where ticket is not null;
-- With no open inference window, even valid leases cannot spend.
do $$
declare
    one uuid:=current_setting('test.ticket1')::uuid;
    two uuid:=current_setting('test.ticket2')::uuid;
begin
    begin
        perform student_private.campus_profile_guard(one,'send');
        raise exception 'Missing funding permitted';
    exception when raise_exception then
        if sqlerrm<>'Student inference window closed or insufficient' then raise; end if;
    end;
    insert into student_private.inference_window(event_id,opens_at,closes_at)
        select event_id,opens_at,closes_at from student_private.campus_profile_pool;
    if (select ceiling from student_private.inference_window)<>20000000
    then raise exception 'Unexpected cap'; end if;
    begin
        update student_private.inference_window set ceiling=20000001;
        raise exception 'Ceiling raised';
    exception when check_violation then null;
    end;
    -- One microdollar short of the second simultaneous request.
    update student_private.inference_window set ceiling=475517;
    set local role written_student_job;
    if not student_private.campus_profile_guard(one,'send')
       or student_private.campus_profile_guard(two,'luna_cost:1',100)
       or student_private.campus_profile_guard(one,'luna_cost:2',100)
       or student_private.campus_profile_guard(one,'sol_cost:1',100)
       or student_private.campus_profile_guard(one,'luna_cost:1',237760)
       or student_private.campus_profile_guard(one,'luna_cost:1',0)
    then raise exception 'Invalid settlement accepted'; end if;
    begin
        perform student_private.campus_profile_guard(two,'send');
        raise exception 'Overlapping reservations exceeded budget';
    exception when raise_exception then
        if sqlerrm<>'Student inference window closed or insufficient' then raise; end if;
    end;
    if not student_private.campus_profile_guard(one,'luna_cost:1',100)
       or student_private.campus_profile_guard(one,'luna_cost:1',1)
       or not student_private.campus_profile_guard(two,'send')
    then raise exception 'Receipt failed to free unused funds exactly once'; end if;
    reset role;
    if (select committed from student_private.inference_window)<>237859
    then raise exception 'Luna spend mismatch'; end if;
    update student_private.inference_window set ceiling=5385859;
    set local role written_student_job;
    if not student_private.campus_sol_reserve(one,250000)
       or student_private.campus_profile_guard(one,'luna_cost:1',1)
       or student_private.campus_profile_guard(one,'luna_cost:2',1)
       or not student_private.campus_profile_guard(one,'sol_cost:2',15000)
    then raise exception 'Joint charge mismatch'; end if;
    reset role;
    if (select committed from student_private.inference_window)<>252859
    then raise exception 'Shared spend mismatch'; end if;
end $$;
set local role authenticated;
select set_config('request.jwt.claim.sub',current_setting('test.owner1'),true);
update storage.objects set version='3' where name=current_setting('test.owner1')||'/'||current_setting('test.filename1');
set local role service_role;
do $$
begin
  if public.student_profile_archive_path(current_setting('test.ticket1')::uuid,current_setting('test.filename1')) is not null
     or public.student_profile_archive_path(current_setting('test.ticket2')::uuid,current_setting('test.filename2')) is null
  then raise exception 'Version pin failed'; end if;
end $$;
reset role;
delete from public.source_connections where user_id=current_setting('test.owner2')::uuid and source='photos';
set local role service_role;
do $$
begin
  if public.student_profile_archive_path(current_setting('test.ticket2')::uuid,current_setting('test.filename2')) is not null
  then raise exception 'Removed source still eligible'; end if;
end $$;
reset role;
select count(*) as approved_leases, (select count(*) from private.campus_profile_runs) as pilot_runs from student_private.campus_profile_runs where ticket is not null;
do $$
begin
    if student_private.campus_profile_guard(current_setting('test.ticket2')::uuid,'luna_cost:1',1)
       or (select committed from student_private.inference_window)<>252859
    then raise exception 'Revocation refunded unacknowledged request'; end if;
end $$;
rollback;
-- Standalone deck test with two new ordinary users and different on-device labels.
begin;
select set_config('test.event',gen_random_uuid()::text,true);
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
reset role;

do $$
declare k integer; me uuid; batch uuid;
begin
  for k in 1..2 loop
    me:=gen_random_uuid();
    batch:=gen_random_uuid();
    perform set_config('test.owner'||k,me::text,true);
    perform set_config('test.filename'||k,replace(gen_random_uuid()::text,'-','')||'.jpg',true);
    perform set_config('test.batch'||k,batch::text,true);
    insert into auth.users(id,email) values(me,me::text||'@example.invalid');
    if exists(select from private.collaborators where user_id=me) then raise exception 'Unexpected member'; end if;
    if not private.profile_test_eligible(me) then raise exception 'Account % ineligible',k; end if;
    insert into public.source_connections(user_id,source,record_count,last_distilled_at)
       select me,s,1,now() from unnest(array['photos','chatgpt']) t(s);
    insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
      values(me,'chatgpt','personality_v4','current','Personality','A fictional account.',
             jsonb_build_object('provider','chatgpt','import_id',batch),now()),
            (me,'photos','photo_summary','library','Library','An image.',jsonb_build_object('images','1','sample',batch::text),now());
  end loop;
end $$;
set local role authenticated;
select current_role;
do $$
declare k int; me text; sample jsonb; d jsonb;
begin
  for k in 1..2 loop
    me:=current_setting('test.owner'||k);
    perform set_config('request.jwt.claim.sub',me,true);
    perform api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98);
    sample:=jsonb_build_object('images',1,'counts',jsonb_build_object(case k when 1 then 'book' else 'mountain' end,1));
    d:=api.student_request_campus_photo_anchors(current_setting('test.batch'||(3-k))::uuid,sample,590000,'campus-photo-anchors-sol-us-v1');
    if d->>'state' is distinct from 'denied' then raise exception 'Wrong selection admitted %',k; end if;
    d:=api.student_request_campus_photo_anchors(current_setting('test.batch'||k)::uuid,sample,590000,'campus-photo-anchors-sol-us-v1');
    if d->>'state' is distinct from 'queued' then raise exception 'Photo deck % %',k,d->>'state'; end if;
  end loop;
end $$;
reset role;
select set_config('request.jwt.claim.sub','',true);
do $$
declare k int; j jsonb; expected text; owner_no int;
begin
  for k in 1..2 loop
    update student_private.campus_profile_pool set next_start=null;
    set local role written_student_job;
    j:=student_private.campus_profile_pool_take(current_setting('test.event')::uuid);
    owner_no:=case j#>>'{data,owner}' when current_setting('test.owner1') then 1 when current_setting('test.owner2') then 2 end;
    if owner_no is null or nullif(current_setting('test.ticket'||owner_no,true),'') is not null then raise exception 'Wrong deck owner'; end if;
    perform set_config('test.ticket'||owner_no,j->>'ticket',true);
    expected:=case owner_no when 1 then 'book' else 'mountain' end;
    if (j#>'{data,photo_sample,counts}') is distinct from jsonb_build_object(expected,1) then raise exception 'Wrong photo tally'; end if;
    reset role;
  end loop;
end $$;
select count(*) as running_decks from student_private.campus_anchors where state='running' and source='photos';
insert into student_private.inference_window(event_id,opens_at,closes_at,ceiling)
    select event_id,opens_at,closes_at,5148000 from student_private.campus_profile_pool;
do $$
declare first_ticket uuid:=current_setting('test.ticket1')::uuid;
        second_ticket uuid:=current_setting('test.ticket2')::uuid;
begin
    set local role written_student_job;
    if not student_private.campus_sol_reserve(first_ticket,21000)
    then raise exception 'Source hold refused'; end if;
    begin
        perform student_private.campus_sol_reserve(second_ticket,22000);
        raise exception 'Overdraw permitted';
    exception when raise_exception then
        if sqlerrm<>'Student inference window closed or insufficient' then raise; end if;
    end;
    if not student_private.campus_profile_guard(first_ticket,'sol_cost:1',3000)
       or student_private.campus_profile_guard(first_ticket,'sol_cost:1',2000)
    then raise exception 'Source settlement mismatch'; end if;
    reset role;
    if (select committed from student_private.inference_window)<>3000
       or (select count(*) from student_private.inference_usage)<>1
       or (select sol_held from student_private.campus_anchors where ticket=second_ticket)<>0
       or (select sum(sol_spent) from student_private.campus_profile_routes)<>21000
    then raise exception 'Partial or duplicate debit'; end if;
end $$;
rollback;
select count(*) as retained_users from auth.users;
