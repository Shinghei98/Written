-- Apply once inside a transaction after student_streaming. One short-lived
-- signal for the student pool, with no account identifier, ticket or evidence.
set local search_path=pg_catalog;
set local lock_timeout='3s';

create table student_private.profile_warm_request (
    singleton boolean primary key default true check(singleton),
    event_id uuid not null,
    expires_at timestamptz not null check(isfinite(expires_at))
);
alter table student_private.profile_warm_request enable row level security;
revoke all on student_private.profile_warm_request from public,anon,authenticated,service_role,
    written_student_worker,written_student_job;

-- Also callable by the database owner before a scheduled demonstration.
-- Never grant the event selector to the app. The dispatch transaction remains
-- the only writer of launch credits and workers alone set readiness. Keep a
-- launch for each remaining job plus the positive balance needed for admission.
create function student_private.prewarm_student_pool(p_event uuid) returns boolean
language plpgsql security invoker set search_path='' as $$
declare t timestamptz:=clock_timestamp();
begin
    insert into student_private.profile_warm_request(event_id,expires_at)
    select e.event_id,t+interval '90 seconds'
      from student_private.campus_profile_pool e
      join student_private.campus_profile_dispatch d on d.singleton
      join student_private.campus_profile_budget b on b.singleton
      join student_private.campus_nova_rehearsal w using(event_id)
     where e.event_id=p_event and not e.paused and w.enabled and w.starts<=t
       and w.ends>t+interval '15 minutes' and e.opens_at<=t and e.closes_at>=w.ends
       and d.pipeline='campus-us-sol-breadth' and d.enabled_until>=e.closes_at
       and d.last_tick between t-interval '3 minutes' and t
       and b.jobs_left>0 and b.calls_left>0 and e.launches_left>b.jobs_left+1
       and d.remaining>0 and student_private.can_start_inference(e)
       and (e.last_launch is null or e.last_launch<t-interval '90 seconds')
       and (e.last_ready is null or e.last_ready<t-interval '30 seconds')
    on conflict(singleton) do update set event_id=excluded.event_id,expires_at=excluded.expires_at
         where student_private.profile_warm_request.expires_at<=t
            or student_private.profile_warm_request.event_id<>excluded.event_id;
    return found;
end $$;
revoke all on function student_private.prewarm_student_pool(uuid) from public,anon,
    authenticated,service_role,written_student_worker,written_student_job;

-- A hint cannot enroll the caller. Do not reveal the presence of other users
-- or whether another request has already warmed the shared pool.
create function api.student_prewarm_profile() returns jsonb
language plpgsql security definer set search_path='' as $$
begin
    if exists(select from student_private.nova96_access(auth.uid()) where decision='active') then
        perform student_private.prewarm_student_pool(event_id)
          from student_private.campus_profile_pool where singleton;
    end if;
    return '{}'::jsonb;
end $$;
revoke all on function api.student_prewarm_profile() from public,anon,authenticated,
    service_role,written_student_worker,written_student_job;
grant execute on function api.student_prewarm_profile() to authenticated;

-- Reuse the authenticated AWS inventory, dispatch lock, existing launch debit,
-- expiry sweep and spend checks. A concurrent real job always wins. Consume a
-- hint even when a task is already provisioning or the pool has been paused.
do $install$
declare
    body text:=pg_get_functiondef('student_gateway.written_profile_pool_dispatch(text,uuid,integer,integer)'::regprocedure);
    mark constant text:='if e.paused or t<e.prewarm_at';
    demand constant text:='    ) demand;';
begin
    if to_regprocedure('student_private.sol_preview(uuid,jsonb)') is null
       or cardinality(string_to_array(body,mark))<>2
       or cardinality(string_to_array(body,demand))<>2
       or cardinality(string_to_array(body,'    n integer;'))<>2
       or position('not student_private.can_start_inference(e)' in body)=0
    then raise exception 'Unexpected student prewarm baseline'; end if;
    body:=replace(body,'    n integer;',E'    n integer;\n    warm_until timestamptz;');
    body:=replace(body,mark,$new$delete from student_private.profile_warm_request
     where event_id=e.event_id returning expires_at into warm_until;
    if e.paused or t<e.prewarm_at$new$);
    execute replace(body,demand,$new$    ) demand;
    if n=0 and p_active=0 and warm_until>t
       and (e.last_launch is null or e.last_launch<t-interval '90 seconds')
       and (e.last_ready is null or e.last_ready<t-interval '30 seconds')
       and exists(select from student_private.campus_nova_rehearsal w
                   where w.event_id=e.event_id and w.enabled and w.starts<=t
                     and w.ends>t+interval '15 minutes')
       and exists(select from student_private.campus_profile_budget b
                   where b.singleton and b.jobs_left>0 and b.calls_left>0
                     and e.launches_left>b.jobs_left+1)
    then n:=1; end if;$new$);
end $install$;
notify pgrst,'reload schema';
