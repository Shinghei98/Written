-- Restored from the applied 0493 migration. No project configuration or credentials.
alter table private.x_replay_config
    add column pilot_owner uuid references public.users(id) on delete set null,
    add column compliance_url text check (
        compliance_url ~ '^https://[a-z0-9]+[.]supabase[.]co/functions/v1/x-replay-compliance$'
    );

create or replace function public.assert_x_replay_available()
returns void language plpgsql security definer set search_path = pg_catalog
as $$
begin
    if auth.uid() is null then raise exception 'signed-in account required'; end if;
    if not exists (
        select from private.x_replay_config
         where id and enabled and pilot_owner = auth.uid() and compliance_url is not null
    ) then
        raise exception 'X replay pilot is disabled for this account' using errcode = 'PT503';
    end if;
end;
$$;

create table private.x_replay_compliance_jobs (
    kind text primary key check (kind in ('tweets', 'users')),
    job_id text check (job_id ~ '^[0-9]{1,25}$'),
    submitted_ids text[],
    lease uuid,
    lease_until timestamptz,
    next_check_at timestamptz not null default now(),
    last_completed_at timestamptz,
    status text not null default 'idle'
);

revoke all on private.x_replay_compliance_jobs from public, anon, authenticated;

insert into private.x_replay_compliance_jobs(kind) values ('tweets'), ('users');

create function public.claim_x_replay_compliance(p_kind text, p_lease uuid)
returns jsonb language plpgsql security definer set search_path = pg_catalog
as $$
declare
    owner_id uuid;
    current_job text;
    submitted text[];
    ids text[];
begin
    select pilot_owner into owner_id from private.x_replay_config where id and enabled;
    if owner_id is null or p_lease is null then return null; end if;
    update private.x_replay_compliance_jobs
       set lease = p_lease, lease_until = now() + interval '4 minutes'
     where kind = p_kind and next_check_at <= now() and coalesce(lease_until, '-infinity') <= now()
     returning job_id, submitted_ids into current_job, submitted;
    if not found then return null; end if;

    if p_kind = 'tweets' then
        select array_agg(distinct item.id order by item.id) into ids
          from public.x_replay_archive_pages as p cross join lateral unnest(p.x_post_ids) as item(id)
         where p.user_id = owner_id;
    else
        select array_agg(distinct item.id order by item.id) into ids
          from public.x_replay_archive_pages as p cross join lateral unnest(p.x_user_ids) as item(id)
         where p.user_id = owner_id;
    end if;
    return jsonb_build_object('job_id', current_job, 'ids', coalesce(ids, '{}'),
        'submitted_ids', coalesce(submitted, '{}'));
end;
$$;

create function public.set_x_replay_compliance_job(
    p_kind text, p_lease uuid, p_job_id text, p_status text, p_submitted_ids text[]
)
returns boolean language plpgsql security definer set search_path = pg_catalog
as $$
begin
    if p_status not in ('created', 'pending', 'complete', 'idle', 'failed') then
        raise exception 'invalid X compliance state';
    end if;
    update private.x_replay_compliance_jobs
       set job_id = p_job_id, status = p_status,
           submitted_ids = case when p_job_id is not null then coalesce(p_submitted_ids, submitted_ids) end,
           lease = case when p_status = 'created' then lease end,
           lease_until = case when p_status = 'created' then lease_until end,
           next_check_at = now() + case p_status when 'complete' then interval '6 hours'
               when 'failed' then interval '1 hour' else interval '10 minutes' end,
           last_completed_at = case when p_status = 'complete' then now() else last_completed_at end
     where kind = p_kind and lease = p_lease and lease_until > now();
    return found;
end;
$$;

revoke all on function public.claim_x_replay_compliance(text, uuid) from public, anon, authenticated;

revoke all on function public.set_x_replay_compliance_job(text, uuid, text, text, text[]) from public, anon, authenticated;

grant execute on function public.claim_x_replay_compliance(text, uuid) to service_role;

grant execute on function public.set_x_replay_compliance_job(text, uuid, text, text, text[]) to service_role;

create function private.schedule_x_replay_compliance()
returns void language plpgsql security definer set search_path = pg_catalog
as $$
declare
    worker_url text;
    worker_secret text;
begin
    select compliance_url into worker_url
      from private.x_replay_config where id and enabled and pilot_owner is not null;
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

revoke all on function private.schedule_x_replay_compliance() from public, anon, authenticated;

select cron.schedule('written-x-replay-compliance', '*/15 * * * *',
    'select private.schedule_x_replay_compliance()');
