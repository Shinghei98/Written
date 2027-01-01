-- Inline once inside the locked student activation transaction, while the
-- original event is retired. No login, schedule, counters or funding here.
-- Reopening preserves the event, receipts, route balances and original grants.
lock table student_private.inference_usage, student_private.campus_spend_ledger
    in share row exclusive mode;
do $closed$
begin
    if (select count(*) from student_private.inference_window)<>1
       or (select count(*) from student_private.campus_spend_month)<>1
       or (select count(*) from student_private.campus_spend_lane)<>1
       or not exists(
           select from student_private.campus_profile_pool e
           join student_private.inference_window w using(event_id)
           join student_private.campus_nova_rehearsal r using(event_id)
           join student_private.campus_profile_dispatch d on d.singleton
           join student_private.campus_profile_budget b on b.singleton
           join student_private.campus_spend_month m on m.approval=e.event_id
           join student_private.campus_spend_lane l on l.month_start=m.month_start and l.lane='profile'
           where e.paused and not r.enabled and not m.enabled and not l.enabled
             and e.opens_at=w.opens_at and e.opens_at=r.starts and e.opens_at=b.opens_at
             and e.closes_at=w.closes_at and e.closes_at=r.ends and e.closes_at=b.closes_at
             and e.closes_at=d.enabled_until and e.closes_at<=clock_timestamp()
             and m.month_start=date_trunc('month',e.opens_at at time zone 'UTC')::date
             and d.pipeline='campus-us-sol-breadth' and d.remaining=0 and e.launches_left=0
             and b.jobs_left=0 and b.calls_left=0 and w.ceiling=20000000
             and w.committed=(select coalesce(sum(coalesce(u.settled,u.reserved)),0)
                              from student_private.inference_usage u where u.event_id=w.event_id))
       or (select rolcanlogin from pg_roles where rolname='written_student_job') is distinct from false
    then raise exception 'Expected one retired student event with intact ledger'; end if;
end $closed$;

-- Permit a non-expiring event only. Finite deadlines keep their old bounds.
-- A separate record of the retired cutoff permits explicit opt-in by returning
-- accounts without reenabling a paused, shortened or manually provisioned route.
alter table student_private.campus_nova_rehearsal
    add column retired_cutoff timestamptz,
    drop constraint campus_nova_rehearsal_check,
    add constraint campus_nova_rehearsal_check check(
        ends>starts and (ends<=starts+interval '2 hours' or ends='infinity'));
update student_private.campus_nova_rehearsal set retired_cutoff=ends where singleton;
alter table student_private.campus_nova_rehearsal alter column retired_cutoff set not null;
alter table student_private.campus_profile_pool
    drop constraint campus_profile_pool_check,
    add constraint campus_profile_pool_check check(
        opens_at between prewarm_at and prewarm_at+interval '20 minutes'
        and closes_at>opens_at+interval '15 minutes'
        and (closes_at<=prewarm_at+interval '24 hours' or closes_at='infinity'));
alter table student_private.campus_profile_budget
    drop constraint campus_profile_budget_check,
    add constraint campus_profile_budget_check check(
        closes_at>opens_at and (closes_at<=opens_at+interval '31 days' or closes_at='infinity'));
alter table student_private.inference_window
    drop constraint inference_window_check,
    add constraint inference_window_check check(
        closes_at>opens_at and (closes_at<=opens_at+interval '2 hours' or closes_at='infinity'));
create unique index inference_single_event on student_private.inference_window ((true));

-- The older ledger meters requests. Pin it to the original approval as well:
-- a calendar rollover can neither strand booked work nor create fresh credit.
create or replace function student_private.spend_month() returns date
language sql stable security invoker set search_path='' as $$
    select date_trunc('month',opens_at at time zone 'UTC')::date
      from student_private.inference_window
$$;

-- This read-side check only avoids futile admissions and task launches.
-- reserve_inference still atomically holds the full model amount before every
-- send. Sol needs $5.148 of headroom, even after a small preceding receipt.
create function student_private.can_start_inference(e student_private.campus_profile_pool)
returns boolean language sql stable strict security invoker set search_path='' as $$
    select exists(select from student_private.inference_window w
        where w.event_id=e.event_id and w.opens_at=e.opens_at and w.closes_at=e.closes_at
          and w.committed<=w.ceiling-5148000)
$$;
revoke all on function student_private.can_start_inference(student_private.campus_profile_pool)
    from public,anon,authenticated,service_role,written_student_worker,written_student_job;

-- Source submission authority still ends after two hours. A sealed receipt
-- from the new event policy can inform a later, separately authorized job.
-- Never reopen retired grants, shortened deadlines or unanswered decks.
-- anchor_current independently checks owner, scope, revision and route state.
create function student_private.sealed_source(a student_private.campus_anchors)
returns boolean language sql stable strict security invoker set search_path='' as $$
    select a.state='complete' and a.source<>'health' and a.ticket is null and a.expires is null
       and a.sol_record is not null and a.sol_path is not null
       and a.valid_until=a.granted_at+interval '2 hours'
       and exists(select from student_private.campus_nova_rehearsal w
                  where w.event_id=a.event_id and w.enabled and a.granted_at>=w.retired_cutoff)
$$;
revoke all on function student_private.sealed_source(student_private.campus_anchors)
    from public,anon,authenticated,service_role,written_student_worker,written_student_job;

do $receipts$
declare body text; old_gate text; old_deadline text;
begin
    body:=pg_get_functiondef('student_private.anchor_current(student_private.campus_anchors)'::regprocedure);
    old_gate:='a.valid_until>clock_timestamp()';
    if cardinality(string_to_array(body,old_gate))<>2 then raise exception 'Unexpected source validity'; end if;
    execute replace(body,old_gate,'(a.valid_until>clock_timestamp() or student_private.sealed_source(a))');
    body:=pg_get_functiondef('student_private.anchor_global_admit()'::regprocedure);
    old_gate:='x.valid_until>clock_timestamp()+interval ''15 minutes''';
    old_deadline:='new.authorized_until:=least(new.authorized_until,a.valid_until);';
    if cardinality(string_to_array(body,old_gate))<>2 or cardinality(string_to_array(body,old_deadline))<>2
    then raise exception 'Unexpected joint receipt policy'; end if;
    body:=replace(body,old_gate,'('||old_gate||' or student_private.sealed_source(x))');
    execute replace(body,old_deadline,'if not student_private.sealed_source(a) then '||old_deadline||' end if;');
end $receipts$;

-- A fresh authenticated dispatch tick establishes queue availability. A worker
-- poll remains distinct and never gets fabricated to admit the first job.
create or replace function student_private.nova96_access(me uuid)
returns table(decision text,deadline timestamptz)
language plpgsql stable strict security invoker set search_path='' as $$
declare t timestamptz:=clock_timestamp(); opened timestamptz; retired timestamptz;
        a student_private.campus_profile_routes;
begin
    select w.starts,w.ends,w.retired_cutoff into opened,deadline,retired
      from student_private.campus_nova_rehearsal w
      join student_private.campus_profile_pool e on e.event_id=w.event_id
      join student_private.campus_profile_budget b on b.singleton
      join student_private.campus_profile_dispatch d on d.singleton
      join student_private.campus_spend_month m on m.month_start=student_private.spend_month()
      join student_private.campus_spend_lane l on l.month_start=m.month_start and l.lane='profile'
     where w.enabled and t>=w.starts and w.ends>t+interval '15 minutes'
       and not e.paused and e.opens_at<=w.starts and e.closes_at>=w.ends and e.launches_left>0
       and d.pipeline='campus-us-sol-breadth' and d.enabled_until>=w.ends and d.remaining>0
       and d.last_tick between t-interval '3 minutes' and t
       and b.opens_at<=w.starts and b.closes_at>=w.ends and b.jobs_left>0 and b.calls_left>=1
       and m.approval=w.event_id and m.enabled and l.enabled and student_private.can_start_inference(e);
    if not found then return; end if;
    select * into a from student_private.campus_profile_routes where user_id=me;
    if found then
        if a.paused or not a.anchors_enabled
           or a.rehearsal_policy is distinct from 'campus-sol-breadth-us-v1'
           or a.allowed_sources is distinct from student_private.nova96_sources()
           or a.rehearsal_joined_at is null or a.rehearsal_joined_at not between opened and t
           or a.rehearsal_96_joined_at is null or a.rehearsal_96_joined_at not between opened and t
        then return; end if;
        if a.expires_at=deadline then decision:='active'; return next; return; end if;
        if a.expires_at<>retired or a.rehearsal_96_joined_at>=retired then return; end if;
    end if;
    if exists(select from student_private.personality_jobs where user_id=me and completed_at is null)
    then return; end if;
    decision:='needs_consent'; return next;
end $$;

create or replace function student_api.campus_rehearsal_status(p_policy text,p_build integer)
returns jsonb language sql stable security definer set search_path='' as $$
    with access as (
        select coalesce((select decision from student_private.nova96_access(auth.uid())
            where p_policy='campus-sol-breadth-us-v1' and p_build in (98,99)),'unavailable') as state
    )
    select jsonb_strip_nulls(jsonb_build_object('state',state,
        'x_state',case when state='active' then student_private.nova96_x_issue(auth.uid()) end)) from access
$$;
create or replace function student_api.join_campus_rehearsal(p_policy text,p_build integer)
returns jsonb language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); t timestamptz; access record;
        unavailable constant jsonb:='{"state":"unavailable"}';
begin
    if me is null or p_policy is distinct from 'campus-sol-breadth-us-v1'
       or p_build is null or p_build not in (98,99)
       or not pg_try_advisory_xact_lock(hashtextextended(me::text,550))
    then return unavailable; end if;
    perform from student_private.campus_nova_rehearsal where singleton for share;
    perform from student_private.campus_profile_routes where user_id=me for update;
    select * into access from student_private.nova96_access(me);
    t:=clock_timestamp();
    if not found or access.deadline<=t+interval '15 minutes' then return unavailable; end if;
    if access.decision='active' then return '{"state":"active"}'; end if;
    if access.decision is distinct from 'needs_consent' then return unavailable; end if;
    update student_private.campus_profile_routes set expires_at=access.deadline
     where user_id=me and rehearsal_policy=p_policy
       and expires_at=(select retired_cutoff from student_private.campus_nova_rehearsal where singleton);
    if not found then
        insert into student_private.campus_profile_routes(
            user_id,expires_at,jobs_left,allowed_sources,anchors_enabled,anchor_jobs_left,
            rehearsal_joined_at,rehearsal_96_joined_at,rehearsal_policy)
        values(me,access.deadline,1,student_private.nova96_sources(),true,22,t,t,p_policy)
        on conflict (user_id) do nothing;
        if not found then return unavailable; end if;
    end if;
    return '{"state":"active"}';
end $$;

-- Preserve all installed consent, archive, overlap, rate and lease logic.
-- Fail closed on drift. The admission functions still demand a fresh tick.
do $demand$
declare f regprocedure; body text; old_gate text; replacement text;
begin
    old_gate:=$a$or e.last_launch is null or e.last_launch not between e.prewarm_at and t
       or e.last_ready is null or e.last_ready not between greatest(t-interval '3 minutes',e.prewarm_at) and t$a$;
    replacement:='or e.launches_left=0 or not student_private.can_start_inference(e)';
    foreach f in array array[
        'student_private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
        'student_private.campus_profile_pool_admit()'::regprocedure]
    loop
        body:=pg_get_functiondef(f);
        if cardinality(string_to_array(body,old_gate))<>2 or position('d.last_tick' in body)=0
        then raise exception 'Unexpected student admission: %',f; end if;
        execute replace(body,old_gate,replacement);
    end loop;

    body:=pg_get_functiondef('student_private.campus_profile_pool_take(uuid)'::regprocedure);
    old_gate:='job:=student_private.sol_take_base(p_event);';
    if cardinality(string_to_array(body,old_gate))<>2 then raise exception 'Unexpected student pickup'; end if;
    execute replace(body,old_gate,$a$if not exists(select from student_private.campus_profile_pool e
         where e.event_id=p_event and student_private.can_start_inference(e)) then return null; end if;
 job:=student_private.sol_take_base(p_event);$a$);

    body:=pg_get_functiondef('student_gateway.written_profile_pool_dispatch(text,uuid,integer,integer)'::regprocedure);
    old_gate:='if e.closes_at<=t+interval ''15 minutes'' or d.remaining=0';
    if cardinality(string_to_array(body,old_gate))<>2 then raise exception 'Unexpected student dispatch'; end if;
    body:=replace(body,old_gate,$a$update student_private.campus_anchors set state='held',ticket=null,expires=null,photo_sample=null
     where event_id=e.event_id and ((state='running' and expires<=t)
          or (state='queued' and (valid_until<=t+interval '15 minutes' or prepare_until<=t)));
    if e.closes_at<=t+interval '15 minutes' or d.remaining=0$a$);
    old_gate:='n:=least(8,e.max_active-p_active,e.launches_left,d.remaining);';
    if cardinality(string_to_array(body,old_gate))<>2 then raise exception 'Unexpected student launch'; end if;
    -- Never start an idle worker, including when a queued source is waiting
    -- for an earlier deck to be answered. Match sol_take_base ordering.
    execute replace(body,old_gate,$a$if p_active>=e.max_active or e.launches_left=0
       or not student_private.can_start_inference(e) then return 0; end if;
    select least(8,e.max_active-p_active,e.launches_left,d.remaining,count(*)) into n from (
        select 1 from student_private.campus_profile_runs r
         where r.pipeline=d.pipeline and r.state='queued' and r.calls=0
           and r.authorized_until>t+interval '15 minutes'
           and student_private.campus_profile_eligible(r)
           and student_private.spend_current('profile',sha256(uuid_send(r.user_id)||uuid_send(r.import_id)))
        union all
        select 1 from student_private.campus_anchors x
         where x.event_id=p_event and x.state='queued' and student_private.sol_pending(x)
           and (x.source='health' or not exists(
             select from student_private.campus_anchors y
              where y.user_id=x.user_id and y.source<>'health' and y.run_id<>x.run_id
                and y.state in ('queued','running','ready')
                and (y.state<>'queued' or (y.granted_at,y.run_id)<(x.granted_at,x.run_id))
                and student_private.sol_pending(y)))
        limit 8
    ) demand;$a$);
end $demand$;
