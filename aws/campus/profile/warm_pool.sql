-- Optional, closed installation after admission.sql and budget/spending.sql.
-- No event, login, schedule, credential or allowance is created by this file.
begin;
set local lock_timeout='3s';
lock table private.campus_profile_routes,private.campus_profile_runs,
           private.campus_profile_dispatch,private.campus_profile_budget,
           private.campus_spend_lane in share row exclusive mode;
do $$ begin
    if exists(select from private.campus_profile_routes)
       or exists(select from private.campus_profile_runs)
       or exists(select from private.campus_profile_dispatch)
       or exists(select from private.campus_profile_budget)
       or exists(select from private.campus_spend_lane where enabled)
       or not exists(select from pg_trigger where tgrelid='private.campus_profile_runs'::regclass
                    and tgname='spend_profile' and tgenabled='O')
    then raise exception 'Expected closed profile processing and installed spending controls'; end if;
end $$;

-- The event ID binds one task revision to one window. Even a paused/expired
-- event fences off one-shot claims until the operator removes the row.
create table private.campus_profile_pool (
    singleton boolean primary key default true check(singleton),
    event_id uuid unique not null check(event_id<>'00000000-0000-0000-0000-000000000000'),
    prewarm_at timestamptz not null check(isfinite(prewarm_at)),
    opens_at timestamptz not null,
    closes_at timestamptz not null,
    max_active integer not null check(max_active between 1 and 16),
    launches_left integer not null check(launches_left between 0 and 1000),
    last_launch timestamptz,
    last_ready timestamptz,
    paused boolean not null default true,
    starts_per_minute integer not null check(starts_per_minute between 1 and 60),
    next_start timestamptz,
    check(opens_at between prewarm_at and prewarm_at+interval '20 minutes'
       and closes_at>opens_at+interval '15 minutes' and closes_at<=prewarm_at+interval '24 hours')
);
alter table private.campus_profile_pool enable row level security;
revoke all on private.campus_profile_pool from public,anon,authenticated,service_role,written_profile_worker;

-- Keep the original claim, lease and payload logic private. One-shot tasks
-- cannot bypass pool pacing or debit the event's job allowance on launch.
-- An empty pool has no row to lock. Hold a shared transaction lock across
-- the check AND the original routine. The mode switch takes it exclusively.
alter function private.campus_profile_take(text) rename to campus_profile_take_once;
alter function public.written_profile_dispatch(text) set schema private;
alter function public.written_profile_heartbeat(text) set schema private;
revoke all on function private.campus_profile_take_once(text),private.written_profile_dispatch(text),
    private.written_profile_heartbeat(text) from public,anon,authenticated,service_role,written_profile_worker;

create function private.campus_profile_take(p_pipeline text default 'campus-v1') returns jsonb
language plpgsql security definer set search_path='' as $$
begin
    if not pg_try_advisory_xact_lock_shared(hashtext('written_campus'),hashtext('profile_mode'))
    then return null; end if;
    if exists(select from private.campus_profile_pool) then return null; end if;
    return private.campus_profile_take_once(p_pipeline);
end $$;
create function public.written_profile_dispatch(p_token text) returns boolean
language plpgsql security definer set search_path='' as $$
begin
    if not pg_try_advisory_xact_lock_shared(hashtext('written_campus'),hashtext('profile_mode'))
    then raise exception 'Dispatch denied' using errcode='42501'; end if;
    if exists(select from private.campus_profile_pool) then
        raise exception 'Dispatch denied' using errcode='42501'; end if;
    return private.written_profile_dispatch(p_token);
end $$;
create function public.written_profile_heartbeat(p_token text) returns boolean
language plpgsql security definer set search_path='' as $$
begin
    if not pg_try_advisory_xact_lock_shared(hashtext('written_campus'),hashtext('profile_mode'))
    then raise exception 'Dispatch denied' using errcode='42501'; end if;
    if exists(select from private.campus_profile_pool) then
        raise exception 'Dispatch denied' using errcode='42501'; end if;
    return private.written_profile_heartbeat(p_token);
end $$;

-- A prewarm heartbeat alone cannot admit an import. The app already maps
-- P0550 to unavailable and rolls back the whole reservation and photo cutoff.
create function private.campus_profile_pool_admit() returns trigger
language plpgsql security definer set search_path='' as $$
declare e private.campus_profile_pool; t timestamptz;
begin
    if not pg_try_advisory_xact_lock_shared(hashtext('written_campus'),hashtext('profile_mode'))
    then raise sqlstate 'P0550'; end if;
    select * into e from private.campus_profile_pool where singleton for share;
    if not found then return new; end if;
    t:=clock_timestamp();
    if e.paused or t<e.opens_at or e.last_launch is null or e.last_launch not between e.prewarm_at and t
       or e.last_ready is null or e.last_ready not between greatest(t-interval '3 minutes',e.prewarm_at) and t
       or new.authorized_until is null or t+interval '15 minutes'>=least(e.closes_at,new.authorized_until)
       or not exists(select from private.campus_profile_dispatch d join private.campus_profile_budget b using(singleton)
                     where d.singleton and d.pipeline=new.pipeline and d.enabled_until>=e.closes_at
                       and b.closes_at>=e.closes_at and d.last_tick between t-interval '3 minutes' and t)
    then raise sqlstate 'P0550'; end if;
    -- Current, renew, send and publication all check this deadline. Preserve
    -- any shorter individual grant even if the event is extended later.
    new.authorized_until:=least(new.authorized_until,e.closes_at);
    return new;
end $$;
revoke all on function private.campus_profile_pool_admit()
    from public,anon,authenticated,service_role,written_profile_worker;
create trigger campus_profile_pool_admit before insert on private.campus_profile_runs
    for each row execute function private.campus_profile_pool_admit();

-- An operator can shorten the window while a ticket is in flight. Retiring
-- or replacing the event must not pass its work to the next event or mode.
create function private.campus_profile_pool_cutoff() returns trigger
language plpgsql security definer set search_path='' as $$
declare deadline timestamptz;
begin
    if tg_op<>'UPDATE' or new.event_id<>old.event_id then
        if not pg_try_advisory_xact_lock(hashtext('written_campus'),hashtext('profile_mode')) then
            raise exception 'Profile mode busy' using errcode='55P03';
        end if;
        -- Claims and ticks lock dispatch before the event. Never wait for
        -- the opposite lock order when changing modes from the event row.
        perform from private.campus_profile_dispatch where singleton for update nowait;
        update private.campus_profile_dispatch set last_tick=null,last_signal=null where singleton;
        if tg_op='INSERT' and exists(select from private.campus_profile_runs
            where state in ('queued','running') and authorized_until>clock_timestamp()) then
            raise exception 'Drain one-shot profiles before prewarming' using errcode='55P03';
        end if;
        if tg_op<>'DELETE' then
            new.last_launch:=null;
            new.last_ready:=null;
            new.next_start:=null;
            if tg_op='INSERT' then return new; end if;
            new.paused:=true;
        end if;
        deadline:=clock_timestamp();
    elsif new.closes_at<old.closes_at then
        deadline:=new.closes_at;
    else
        return new;
    end if;
    update private.campus_profile_runs set authorized_until=deadline
     where pipeline='campus-us-sol61' and state in ('queued','running') and authorized_until>deadline;
    if tg_op='DELETE' then return old; end if;
    return new;
end $$;
revoke all on function private.campus_profile_pool_cutoff()
    from public,anon,authenticated,service_role,written_profile_worker;
create trigger campus_profile_pool_cutoff before insert or update of event_id,closes_at or delete
    on private.campus_profile_pool for each row execute function private.campus_profile_pool_cutoff();

-- NULL = retire, {} = wait without a ticket, otherwise one authorized job.
-- Lock dispatch before event in both claim and scheduler paths. Launches
-- consume launches_left only. A successful job lease consumes remaining.
create function private.campus_profile_pool_take(p_event uuid) returns jsonb
language plpgsql volatile security definer set search_path='' as $$
declare
    d private.campus_profile_dispatch;
    e private.campus_profile_pool;
    t timestamptz;
    job jsonb;
begin
    select * into d from private.campus_profile_dispatch where singleton for update;
    if not found then return null; end if;
    select * into e from private.campus_profile_pool where singleton and event_id=p_event for update;
    if not found then return null; end if;
    t:=clock_timestamp();
    if e.paused or t<e.prewarm_at or t+interval '15 minutes'>=e.closes_at
       or e.last_launch is null or e.last_launch not between e.prewarm_at and t
       or d.pipeline<>'campus-us-sol61' or d.remaining=0 or d.enabled_until<e.closes_at
       or d.last_tick is null or d.last_tick<=t-interval '3 minutes' or d.last_tick>t
    then return null; end if;
    if not exists(select from private.campus_spend_month m join private.campus_spend_lane l using(month_start)
                  where m.month_start=private.spend_month() and m.enabled and l.enabled and l.lane='profile')
       or not exists(select from private.campus_profile_budget b
                     where b.singleton and b.opens_at<=greatest(t,e.opens_at) and b.closes_at>=e.closes_at)
    then return null; end if;
    -- A launch can fail after spending its allowance. Wait for a real poll
    -- before admitting users, with at most one readiness write per 15s.
    if e.last_ready is null or e.last_ready<t-interval '15 seconds' then
        update private.campus_profile_pool set last_ready=t where singleton;
    end if;
    if t<e.opens_at or t<e.next_start then return '{}'::jsonb; end if;
    if (select count(*) from private.campus_profile_runs
        where pipeline=d.pipeline and state='running')>=e.max_active then return '{}'::jsonb; end if;
    -- Roll back the attempt on a repriced or expiring reservation. Hold
    -- just that import so it cannot keep all other students from starting.
    begin
        job:=private.campus_profile_take_once(d.pipeline);
        if job is null then return '{}'::jsonb; end if;
        -- Also fence a valid import that was queued before this event.
        update private.campus_profile_runs set authorized_until=e.closes_at
         where ticket=(job->>'ticket')::uuid and authorized_until>e.closes_at;
        t:=clock_timestamp();
        if d.last_tick<=t-interval '3 minutes' or t+interval '15 minutes'>=e.closes_at
        then raise sqlstate 'P0560'; end if;
        if not exists(select from private.campus_profile_runs r
            where r.ticket=(job->>'ticket')::uuid and r.authorized_until>t+interval '15 minutes'
              and private.spend_current('profile',sha256(uuid_send(r.user_id)||uuid_send(r.import_id))))
        then raise sqlstate 'P0561'; end if;
    exception when sqlstate 'P0560' then return null;
    when sqlstate 'P0561' then
        update private.campus_profile_runs set state='held'
         where user_id=(job->'data'->>'owner')::uuid and import_id=(job->'data'->>'import')::uuid
           and revision=job->'data'->>'revision' and state='queued' and calls=0;
        return '{}'::jsonb;
    end;
    update private.campus_profile_dispatch set remaining=remaining-1 where singleton;
    update private.campus_profile_pool
       set next_start=t+interval '60 seconds'/e.starts_per_minute where singleton;
    return job;
end $$;
revoke all on function private.campus_profile_take(text),private.campus_profile_pool_take(uuid),
    public.written_profile_dispatch(text),public.written_profile_heartbeat(text)
    from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function private.campus_profile_take(text),private.campus_profile_pool_take(uuid)
    to written_profile_worker;
grant execute on function public.written_profile_dispatch(text),public.written_profile_heartbeat(text)
    to anon;
notify pgrst,'reload schema';
commit;
