-- Read-only operator check after admission.sql. No route changes, trigger,
-- token, identity, report text or new client-facing function.
with queues as (
    select count(*) filter (where r.state='queued') as queued,
           count(*) filter (where r.state='running') as running,
           count(*) filter (where r.state='running' and r.expires<=now()) as expired_leases,
           count(*) filter (where r.state='held' and c.revoked_at is null) as held,
           count(*) filter (where r.state in ('running','queued') and r.authorized_until<=now()) as timed_out,
           count(*) filter (where r.state='complete') as published,
           count(*) filter (where r.state='held' and r.calls>0) as reconcile_submissions,
           min(c.granted_at) filter (where r.state='queued') as oldest_queued_grant,
           count(*) filter (where r.state in ('queued','running') and c.attempts>1) as retrying,
           min(r.authorized_until) filter (where r.state='queued') as earliest_deadline
      from private.campus_profile_runs r
      left join private.campus_profile_consent c using(user_id,import_id,revision)
     where r.pipeline='campus-us-sol61'
), grants as (
    -- Include superseded and withdrawn grants whose current job may be gone.
    -- These are retained attempt counters, not an invoice or a window ledger.
    select coalesce(sum(reserved_calls),0) as retained_reserved_calls,
           coalesce(sum(submitted),0) as retained_submissions,
           coalesce(sum(greatest(attempts-1,0)),0) as retained_retries
      from private.campus_profile_consent
)
select now() as checked_at,
       case when d.singleton is null or d.pipeline<>'campus-us-sol61' or d.enabled_until<=now()
                then 'off'
            when not isfinite(d.enabled_until) or d.last_tick>now() then 'invalid'
            when d.last_tick is null or d.last_tick<=now()-interval '3 minutes' then 'stale'
            when d.remaining=0 then 'launch limit'
            else 'fresh' end as profile_dispatch,
       case when b.singleton is null or b.opens_at>now() or b.closes_at<=now() then 'closed'
            when b.jobs_left=0 or b.calls_left<2 then 'exhausted' else 'available' end as reservations,
       d.last_tick, d.enabled_until, d.remaining as signals_left,
       b.closes_at, b.jobs_left, b.calls_left, b.seconds_per_start,
       (select count(*) from private.campus_profile_routes a
          where not a.paused and a.expires_at>now() and a.jobs_left>0) as routes_with_capacity,
       q.*, g.*,
       coalesce(isfinite(s.enabled_until) and s.enabled_until>now()
                and s.last_tick>now()-interval '3 minutes' and s.last_tick<=now(),false) as sticker_tick_fresh,
       coalesce(isfinite(s.pet_checked_until) and s.pet_checked_until>now(),false) as pet_check_current
  from queues q
  cross join grants g
  left join private.campus_profile_dispatch d on d.singleton
  left join private.campus_profile_budget b on b.singleton
  left join private.sticker_dispatch_config s on s.singleton;
