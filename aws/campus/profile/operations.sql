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
           min(r.authorized_until) filter (where r.state='queued') as earliest_deadline
      from private.campus_profile_runs r
      left join private.campus_profile_consent c using(user_id,import_id,revision)
     where r.pipeline='campus-us-sol61'
)
select now() as checked_at,
       case when d.singleton is null or d.pipeline<>'campus-us-sol61' or d.enabled_until<=now()
                then 'off'
            when d.last_tick is null or d.last_tick<=now()-interval '3 minutes' then 'stale'
            when d.remaining=0 then 'launch limit'
            else 'fresh' end as profile_dispatch,
       case when b.singleton is null or b.opens_at>now() or b.closes_at<=now() then 'closed'
            when b.jobs_left=0 or b.calls_left<2 then 'exhausted' else 'available' end as reservations,
       d.last_tick, d.enabled_until, d.remaining as signals_left,
       b.closes_at, b.jobs_left, b.calls_left, b.seconds_per_start,
       (select count(*) from private.campus_profile_routes a
          where not a.paused and a.expires_at>now() and a.jobs_left>0) as routes_with_capacity,
       q.*,
       coalesce(s.enabled_until>now() and s.last_tick>now()-interval '3 minutes',false) as sticker_tick_fresh,
       coalesce(s.pet_checked_until>now(),false) as pet_check_current
  from queues q
  left join private.campus_profile_dispatch d on d.singleton
  left join private.campus_profile_budget b on b.singleton
  left join private.sticker_dispatch_config s on s.singleton;
