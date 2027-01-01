-- Read-only. Run as the project owner in the SQL editor. Keep these account
-- identifiers private. Amounts use the worker's conservative receipt pricing.
-- A ticket is counted once even if it submits multiple Luna batches. This is
-- usage, not a count of published profiles. A lost receipt remains on hold.
with usage_by_account as (
    select a.user_id,
           count(distinct u.lease_hash) filter(where a.stage='source') as source_reviews,
           count(distinct u.lease_hash) filter(where a.stage='personality') as profile_requests,
           count(*) filter(where u.model='sol') as sol_calls,
           count(*) filter(where u.model='luna') as luna_calls,
           coalesce(sum(u.settled) filter(where u.model='sol'),0) as sol,
           coalesce(sum(u.settled) filter(where u.model='luna'),0) as luna,
           coalesce(sum(u.reserved) filter(where u.settled is null),0) as held,
           max(a.started_at) as last_request
    from student_private.inference_usage u
    left join student_private.inference_accounts a using(lease_hash)
    group by a.user_id
)
select coalesce(user_id::text,'Earlier or unlinked usage') as account,
       source_reviews,profile_requests,sol_calls,luna_calls,
       round(sol/1000000.0,6) as sol_usd, round(luna/1000000.0,6) as luna_usd,
       round((sol+luna)/1000000.0,6) as settled_usd,
       round(held/1000000.0,6) as held_usd,
       round((sol+luna+held)/1000000.0,6) as committed_usd,
       last_request
from usage_by_account order by last_request desc nulls last;
