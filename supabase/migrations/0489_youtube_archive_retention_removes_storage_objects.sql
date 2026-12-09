-- Storage removals go through the Storage API so they remove the physical blobs.
create table private.youtube_archive_retention_config (
    id boolean primary key default true check (id),
    url text not null,
    secret text not null check (length(secret) >= 32)
);

alter table private.youtube_archive_retention_config enable row level security;
revoke all on private.youtube_archive_retention_config from public, anon, authenticated, service_role;

-- Use the earlier of arrival and capture. A delayed upload, an upsert, or a
-- retry must never extend the retention window. Legacy names can still be read.
create function public.expired_youtube_raw_archive_keys(p_limit integer)
returns table (object_key text)
language sql
stable
security definer
set search_path = pg_catalog
as $$
    select object.name
      from storage.objects as object
      cross join lateral (
          select coalesce(
              substring(split_part(split_part(object.name, '/', 2), '__', 2) from '^([0-9]{13})_'),
              substring(split_part(split_part(object.name, '/', 2), '__', 3) from '^([0-9]{13})[.]json[.]gz$')
          ) as captured_ms
      ) as capture
     where object.bucket_id = 'raw-source-archives'
       and left(split_part(object.name, '/', 2), 9) = 'youtube__'
       and split_part(object.name, '/', 3) = ''
       and least(object.created_at, to_timestamp(capture.captured_ms::bigint / 1000.0))
           <= statement_timestamp() - interval '29 days'
     order by least(object.created_at, to_timestamp(capture.captured_ms::bigint / 1000.0)), object.name
     limit greatest(0, least(coalesce(p_limit, 0), 100));
$$;

revoke all on function public.expired_youtube_raw_archive_keys(integer) from public, anon, authenticated;
grant execute on function public.expired_youtube_raw_archive_keys(integer) to service_role;

create or replace function public.sweep_youtube_raw_archives()
returns bigint
language plpgsql
security definer
set search_path = pg_catalog
as $$
declare
    config private.youtube_archive_retention_config;
begin
    select * into config from private.youtube_archive_retention_config where id;
    if not found then
        raise exception 'The YouTube archive retention worker is not configured';
    end if;
    return net.http_post(
        url := config.url,
        headers := jsonb_build_object(
            'Content-Type', 'application/json',
            'x-youtube-archive-retention-secret', config.secret
        ),
        body := '{}'::jsonb,
        timeout_milliseconds := 60000
    );
end;
$$;

-- No app calls this old metadata-only RPC. The app and account-deletion worker
-- now remove objects directly via Storage.
drop function api.forget_raw_archives();

select cron.schedule(
    'youtube-raw-archive-retention',
    '29 * * * *',
    $$select public.sweep_youtube_raw_archives()$$
);
