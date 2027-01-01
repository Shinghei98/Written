-- PGlite only. Requires a newly opened synthetic student session.
-- Exercise build 98, dispatch and two unrelated accounts. Roll back fixtures.
begin;
select set_config('test.event',event_id::text,true) from student_private.campus_profile_pool;
select set_config('test.one',gen_random_uuid()::text,true);
select set_config('test.two',gen_random_uuid()::text,true);
insert into auth.users(id) values(current_setting('test.one')::uuid),(current_setting('test.two')::uuid);
select set_config('request.jwt.claim.sub',current_setting('test.one'),true);
do $$
begin
    if not exists(
        select from student_private.campus_profile_pool p
          join student_private.campus_nova_rehearsal r using(event_id)
          join student_private.inference_window w using(event_id)
          join student_private.campus_profile_dispatch d on d.singleton
          join student_private.campus_profile_budget b on b.singleton
          join pg_roles j on j.rolname='written_student_job'
        where p.closes_at-p.opens_at=interval '2 hours'
          and p.opens_at=r.starts and r.starts=w.opens_at and w.opens_at=b.opens_at
          and p.closes_at=r.ends and r.ends=w.closes_at and w.closes_at=d.enabled_until
          and d.enabled_until=b.closes_at and b.closes_at=j.rolvaliduntil and j.rolcanlogin
          and p.last_ready is null and p.last_launch is null and d.last_tick is null
          and b.max_photos>=7980 and b.max_bytes>=7980::bigint*400000
          and p.max_active=2 and p.launches_left=8 and r.enabled)
       or exists(select from private.collaborators)
    then raise exception 'Mismatched session'; end if;
end $$;

set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98)->>'state' is distinct from 'unavailable'
    then raise exception 'Unexpected admission before dispatch'; end if;
end $$;
set local role anon;
do $$ begin
    if public.student_written_profile_pool_dispatch(repeat('a',64), current_setting('test.event')::uuid,0,2) <> 2
    then raise exception 'Expected two worker slots'; end if;
end $$;
set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98)->>'state' is distinct from 'unavailable'
    then raise exception 'Unexpected admission before worker readiness'; end if;
end $$;
set local role written_student_job;
do $$ begin
    if student_private.campus_profile_pool_take(current_setting('test.event')::uuid) is distinct from '{}'::jsonb
    then raise exception 'First pool poll failed'; end if;
end $$;
set local role authenticated;
do $$ declare who text;
begin
    foreach who in array array[current_setting('test.one'),current_setting('test.two')] loop
        perform set_config('request.jwt.claim.sub',who,true);
        if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',97)->>'state' is distinct from 'unavailable'
           or api.student_campus_rehearsal_status('campus-sol-breadth-us-v1',98)->>'state' is distinct from 'needs_consent'
           or api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98)->>'state' is distinct from 'active'
        then raise exception 'Expected explicit admission from each student'; end if;
    end loop;
end $$;
reset role;
do $$ begin
    if (select count(*) from student_private.campus_profile_routes
        where 'photos'=any(allowed_sources) and cardinality(allowed_sources)=22
          and jobs_left=1 and anchor_jobs_left=22)<>2
       or exists(select from private.campus_profile_routes)
       or exists(select from private.campus_profile_dispatch)
       or exists(select from private.campus_profile_budget)
       or exists(select from private.campus_spend_month)
    then raise exception 'Wrong new routes or changed pilot state'; end if;
end $$;
-- Emulate the last fifteen minutes for a third authenticated owner.
update student_private.campus_nova_rehearsal set ends=clock_timestamp()+interval '14 minutes';
update student_private.campus_profile_pool set closes_at=clock_timestamp()+interval '14 minutes',
    prewarm_at=prewarm_at-interval '3 minutes',opens_at=opens_at-interval '3 minutes';
select set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
insert into auth.users(id) values(auth.uid());
set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',98)->>'state' is distinct from 'unavailable'
    then raise exception 'Admitted during drain'; end if;
end $$;
set local role anon;
do $$ begin
    if public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,2) <> 0
    then raise exception 'Launched during drain'; end if;
end $$;
set local role written_student_job;
do $$ begin
    if student_private.campus_profile_pool_take(current_setting('test.event')::uuid) is not null
    then raise exception 'Worker failed to retire during drain'; end if;
end $$;
rollback;
