-- Use the same eligibility check as connected imports. Both preflight and
-- ingest call this function. The archive tables keep their existing owner RLS.
begin;

create or replace function public.assert_x_replay_available()
returns void language plpgsql security definer set search_path = pg_catalog
as $$
begin
    if auth.uid() is null then raise exception 'signed-in account required'; end if;
    if not private.profile_test_eligible(auth.uid()) or not exists (
        select from private.x_replay_config where id and enabled and compliance_url is not null
    ) then
        raise exception 'X replay pilot is disabled for this account' using errcode = 'PT503';
    end if;
end;
$$;

-- The service checks distinct X IDs across all retained pages, including
-- archives whose owner later becomes ineligible. Never return IDs to clients.
create or replace function public.claim_x_replay_compliance(p_kind text, p_lease uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog
as $$
declare
    current_job text;
    submitted text[];
    ids text[];
begin
    if p_lease is null or not exists (
        select from private.x_replay_config where id and enabled and compliance_url is not null
    ) then return null; end if;
    update private.x_replay_compliance_jobs
       set lease = p_lease, lease_until = now() + interval '4 minutes'
     where kind = p_kind and next_check_at <= now() and coalesce(lease_until, '-infinity') <= now()
     returning job_id, submitted_ids into current_job, submitted;
    if not found then return null; end if;

    if p_kind = 'tweets' then
        select array_agg(distinct item.id order by item.id) into ids
          from public.x_replay_archive_pages as p cross join lateral unnest(p.x_post_ids) as item(id);
    else
        select array_agg(distinct item.id order by item.id) into ids
          from public.x_replay_archive_pages as p cross join lateral unnest(p.x_user_ids) as item(id);
    end if;
    return jsonb_build_object('job_id', current_job, 'ids', coalesce(ids, '{}'),
        'submitted_ids', coalesce(submitted, '{}'));
end;
$$;

-- Removing the original pilot account must not stop cleanup for everyone else.
create or replace function private.schedule_x_replay_compliance()
returns void language plpgsql security definer set search_path = pg_catalog
as $$
declare
    worker_url text;
    worker_secret text;
begin
    select compliance_url into worker_url
      from private.x_replay_config where id and enabled;
    if worker_url is null then return; end if;
    select decrypted_secret into worker_secret from vault.decrypted_secrets
     where name = 'written_x_replay_compliance_scheduler';
    if worker_secret is null then return; end if;
    perform net.http_post(
        url := worker_url,
        headers := jsonb_build_object('Content-Type', 'application/json', 'x-written-x-scheduler', worker_secret),
        body := '{}'::jsonb,
        timeout_milliseconds := 90000
    );
end;
$$;

commit;
