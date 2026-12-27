-- Optional, after warm_pool.sql. No event, access window, allowance or rule
-- is created here. Never expose lease or account data to the ECS launcher.
begin;
set local lock_timeout='3s';
lock table private.campus_profile_dispatch,private.campus_profile_pool in share row exclusive mode;
do $$ begin
    if exists(select from private.campus_profile_dispatch)
       or exists(select from private.campus_profile_pool)
    then raise exception 'Install with dispatch and pool closed'; end if;
end $$;

create function public.written_profile_pool_dispatch(p_token text,p_event uuid,p_active integer,p_capacity integer)
returns integer language plpgsql volatile security definer set search_path='' as $$
declare
    d private.campus_profile_dispatch;
    e private.campus_profile_pool;
    t timestamptz;
    n integer;
begin
    if p_token is null or octet_length(p_token)<>64 or p_token !~ '^[a-f0-9]{64}$'
       or p_active is null or p_active not between 0 and 16 then
        raise exception 'Dispatch denied' using errcode='42501';
    end if;
    select * into d from private.campus_profile_dispatch
     where singleton and pipeline='campus-us-sol61' and token_sha=sha256(convert_to(p_token,'UTF8')) for update;
    if not found then raise exception 'Dispatch denied' using errcode='42501'; end if;
    select * into e from private.campus_profile_pool where singleton and event_id=p_event for update;
    -- Reject release drift before consuming launch credits or changing the heartbeat.
    if not found or p_capacity is distinct from e.max_active or p_active>e.max_active then
        raise exception 'Dispatch denied' using errcode='42501';
    end if;
    t:=clock_timestamp();
    if e.paused or t<e.prewarm_at or t>=e.closes_at or d.enabled_until<e.closes_at then return 0; end if;
    update private.campus_profile_dispatch set last_tick=t where singleton;
    -- A saturated pool still has to retire stale leases. Never reclaim a job
    -- with a possible paid send, including during the final drain interval.
    update private.campus_profile_runs r
       set state=case when r.calls=0 and private.campus_profile_eligible(r)
                      and r.authorized_until>t+interval '15 minutes'
                      and exists(select from private.campus_profile_consent c
                             where (c.user_id,c.import_id)=(r.user_id,r.import_id)
                               and c.attempts<3 and c.submitted=0)
                      then 'queued' else 'held' end,
           expires=null,ticket=null,pinned=null
     where r.pipeline=d.pipeline and r.state='running' and r.expires<=t;
    -- The ordinary attempt trigger may requeue an expired pre-send lease.
    -- Apply the pool's stricter pickup deadline after that trigger has run.
    -- Leave active leases free to finish during the drain.
    update private.campus_profile_runs r set state='held'
     where r.pipeline=d.pipeline and r.state='queued'
       and least(e.closes_at,r.authorized_until)<=t+interval '15 minutes';
    if e.closes_at<=t+interval '15 minutes' or d.remaining=0
       or e.last_launch>t-interval '45 seconds'
       or not exists(select from private.campus_profile_budget b where b.singleton
            and b.opens_at<=greatest(t,e.opens_at) and b.closes_at>=e.closes_at)
       or not exists(select from private.campus_spend_month m join private.campus_spend_lane l using(month_start)
            where m.month_start=private.spend_month() and m.enabled and l.enabled and l.lane='profile')
    then return 0; end if;
    -- ECS inventory includes provisioning tasks but is eventually consistent.
    -- Never refund an uncertain start, even if only part of a batch launches.
    n:=least(8,e.max_active-p_active,e.launches_left,d.remaining);
    if n>0 then
        update private.campus_profile_pool set launches_left=launches_left-n,last_launch=t where singleton;
    end if;
    return n;
end $$;
revoke all on function public.written_profile_pool_dispatch(text,uuid,integer,integer)
    from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function public.written_profile_pool_dispatch(text,uuid,integer,integer) to anon;
notify pgrst,'reload schema';
commit;
