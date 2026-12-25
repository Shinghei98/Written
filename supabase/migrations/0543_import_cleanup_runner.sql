-- A disconnect retires a folder in the same transaction as the database reset.
-- A failed delivery leaves its job due for another attempt, including after a
-- worker crash or a lost Storage response. No credential leaves the project.
begin;
set local lock_timeout = '3s';

create table private.import_cleanup_config (
    id boolean primary key default true check (id),
    worker_url text not null check (
        worker_url ~ '^https://[a-z0-9]+[.]supabase[.]co/functions/v1/import-cleanup$'
    )
);
revoke all on private.import_cleanup_config from public, anon, authenticated, service_role;

alter table private.import_cleanup_jobs
    add column ticket uuid unique,
    add column due_at timestamptz not null default now(),
    add column attempts integer not null default 0,
    add column empty_since timestamptz;
create index import_cleanup_due on private.import_cleanup_jobs(due_at);

create function private.schedule_import_cleanup()
returns void language plpgsql security definer set search_path = pg_catalog
as $$
declare
    endpoint text;
    job record;
    dispatch uuid;
begin
    select worker_url into endpoint from private.import_cleanup_config where id;
    if endpoint is null then return; end if;

    for job in
        select id from private.import_cleanup_jobs
         where due_at <= now() order by due_at, id limit 4 for update skip locked
    loop
        dispatch := gen_random_uuid();
        -- Pre-book the retry before dispatch. Each successful slice releases
        -- the lease early. Consecutive failures back off from 2 to 32 minutes.
        update private.import_cleanup_jobs
           set ticket = dispatch, due_at = now() + interval '2 minutes' * (1 << attempts),
               attempts = least(attempts + 1, 4)
         where id = job.id;
        perform net.http_post(
            url := endpoint, headers := jsonb_build_object(
                'Content-Type', 'application/json', 'x-written-cleanup-ticket', dispatch
            ),
            body := '{}'::jsonb, timeout_milliseconds := 90000
        );
    end loop;
end;
$$;
revoke all on function private.schedule_import_cleanup() from public, anon, authenticated, service_role;

-- Each call consumes the previous ticket under a row lock. Only this RPC can
-- select files. The HTTP request supplies no user, bucket, folder or filename.
create function public.next_import_cleanup_batch(p_ticket uuid, p_yield boolean default false)
returns jsonb language plpgsql security definer set search_path = pg_catalog
as $$
declare
    job private.import_cleanup_jobs%rowtype;
    bucket text;
    keys text[];
    next_ticket uuid;
begin
    select * into job from private.import_cleanup_jobs
     where ticket = p_ticket and due_at > clock_timestamp() for update;
    if not found then return null; end if;

    -- A flat legacy folder also contains every new generation as a subfolder.
    -- Only direct filenames in the retired folder may enter a Storage DELETE.
    select batch.bucket_id, array_agg(batch.name order by batch.name) into bucket, keys
      from (
         select o.bucket_id, o.name
           from storage.objects o
          where o.bucket_id in ('library-photos', 'raw-source-archives')
            and o.name like job.retired_root || '/%'
            and substr(o.name, length(job.retired_root) + 2) ~ '^[^/]+$'
          order by o.bucket_id, o.name limit 100
      ) batch group by batch.bucket_id order by batch.bucket_id limit 1;

    if keys is null then
        -- Confirm empty on a second sweep, allowing an already started
        -- transfer to settle before dropping the durable record.
        if job.empty_since <= now() - interval '1 minute' then
            delete from private.import_cleanup_jobs where id = job.id;
        else
            update private.import_cleanup_jobs
               set ticket = null, attempts = 0, empty_since = now(), due_at = now() + interval '1 minute'
             where id = job.id;
        end if;
        return jsonb_build_object('finished', true);
    end if;
    -- Account deletion can remove the generation record while an empty
    -- legacy job still awaits its second sweep. Check before issuing keys.
    if private.import_storage_root(job.user_id) is not distinct from job.retired_root then
        raise exception 'Refusing to clean the current import folder';
    end if;
    if p_yield then
        update private.import_cleanup_jobs
           set ticket = null, attempts = 0, empty_since = null, due_at = now()
         where id = job.id;
        return jsonb_build_object('finished', true);
    end if;

    next_ticket := gen_random_uuid();
    update private.import_cleanup_jobs set ticket = next_ticket, empty_since = null where id = job.id;
    return jsonb_build_object('ticket', next_ticket, 'owner', job.user_id, 'root', job.retired_root,
                              'bucket', bucket, 'keys', keys);
end;
$$;

revoke all on function public.next_import_cleanup_batch(uuid, boolean) from public, anon, authenticated;
grant execute on function public.next_import_cleanup_batch(uuid, boolean) to service_role;
select cron.schedule('written-import-cleanup', '* * * * *', 'select private.schedule_import_cleanup()');
commit;
