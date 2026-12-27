-- Operator readback. Unit: micro-USD. Never expose receipts, sponsors or identifiers.
with now_month as (
    select private.spend_month() as month_start
), periods as (
    select month_start from now_month
    union select month_start from private.campus_spend_ledger where actual is null
), totals as (
    select month_start,lane,sum(units) as booked_units,coalesce(sum(actual),0) as settled,
           coalesce(sum(reserved) filter(where actual is null),0) as held,
           count(*) filter(where actual is null) as pending,
           count(*) filter(where actual>reserved) as overruns,
           min(booked_at) filter(where actual is null) as oldest_hold
      from private.campus_spend_ledger group by month_start,lane
), spend as (
    select p.month_start,l.lane,coalesce(m.ceiling,0) as monthly_limit,
           coalesce(m.enabled and c.enabled,false) as enabled,
           coalesce(c.max_units,0) as unit_limit,coalesce(t.booked_units,0) as booked_units,
           coalesce(c.ceiling,0) as lane_limit, coalesce(t.settled,0) as settled,coalesce(t.held,0) as held,
           coalesce(t.pending,0) as pending,coalesce(t.overruns,0) as overruns,t.oldest_hold,
           coalesce(sum(t.settled+t.held) over (partition by p.month_start),0) as monthly_exposure
      from periods p cross join (values ('profile'),('origin'),('pet')) l(lane)
      left join private.campus_spend_month m using(month_start)
      left join private.campus_spend_lane c on (c.month_start,c.lane)=(p.month_start,l.lane)
      left join totals t on (t.month_start,t.lane)=(p.month_start,l.lane)
)
select *,case when month_start<>(select month_start from now_month) then 'prior holds'
              when not enabled then 'closed'
              when monthly_exposure>=monthly_limit or settled+held>=lane_limit or booked_units>=unit_limit then 'exhausted'
              when lane<>'profile' and monthly_exposure*100>=monthly_limit::numeric*85 then 'optional paused'
              when monthly_exposure*100>=monthly_limit::numeric*70 then 'warning'
              else 'below warning' end as status
from spend order by month_start,lane;
