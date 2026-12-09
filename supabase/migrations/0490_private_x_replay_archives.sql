-- A replaceable X snapshot uses Postgres so expiry and compliance requests
-- erase the actual content transactionally.
create table public.x_replay_archives (
    user_id uuid primary key references public.users(id) on delete cascade,
    run_id uuid not null,
    captured_at timestamptz not null,
    expires_at timestamptz not null,
    snapshot jsonb not null,
    x_post_ids text[] not null,
    x_user_ids text[] not null
);

alter table public.x_replay_archives enable row level security;
revoke all on public.x_replay_archives from public, anon, authenticated;
grant select on public.x_replay_archives to authenticated;
create policy "owner reads current X replay snapshot" on public.x_replay_archives
    for select to authenticated
    using (user_id = (select auth.uid()) and expires_at > now());

create index x_replay_expiry on public.x_replay_archives (expires_at);
create index x_replay_post_ids on public.x_replay_archives using gin (x_post_ids);
create index x_replay_user_ids on public.x_replay_archives using gin (x_user_ids);

-- Real archives remain disabled until this environment is connected to
-- the X project's approved content-compliance process.
create table private.x_replay_config (
    id boolean primary key default true check (id),
    enabled boolean not null default false
);
revoke all on private.x_replay_config from public, anon, authenticated;
insert into private.x_replay_config default values;

create function public.assert_x_replay_available()
returns void
language plpgsql
security definer
set search_path = pg_catalog
as $$
begin
    if auth.uid() is null then raise exception 'signed-in account required'; end if;
    if not exists (select from private.x_replay_config where id and enabled) then
        raise exception 'X replay pilot is disabled' using errcode = 'PT503';
    end if;
end;
$$;
revoke all on function public.assert_x_replay_available() from public, anon;
grant execute on function public.assert_x_replay_available() to authenticated;

-- Suppress retries carrying content captured before a compliance notice or
-- before an account disconnected. The entries can expire after pending data.
create table private.x_replay_invalidations (
    kind text not null check (kind in ('post', 'x_user', 'owner')),
    subject_id text not null,
    invalidated_at timestamptz not null default now(),
    primary key (kind, subject_id)
);
revoke all on private.x_replay_invalidations from public, anon, authenticated;

create function public.save_x_replay_archive(p_snapshot jsonb)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog
as $$
declare
    caller uuid := auth.uid();
    capture_id uuid := (p_snapshot->>'runID')::uuid;
    captured timestamptz := (p_snapshot->>'capturedAt')::timestamptz;
    deadline timestamptz := captured + interval '23 hours';
    author_id text := p_snapshot->>'accountID';
    endpoint text;
    page jsonb;
    item jsonb;
    items jsonb;
    ref jsonb;
    refs jsonb;
    post_ids text[] := '{}';
    user_ids text[] := '{}';
    endpoints text[] := '{}';
    item_count integer := 0;
begin
    perform public.assert_x_replay_available();
    if capture_id is null or captured is null or deadline <= now()
       or captured > now() + interval '1 minute'
       or author_id is null or author_id !~ '^[0-9]{1,25}$'
       or coalesce(p_snapshot->>'username', '') = ''
       or jsonb_typeof(p_snapshot->'pages') is distinct from 'array'
       or length(p_snapshot::text) > 2000000 then
        raise exception 'invalid X snapshot';
    end if;
    if jsonb_array_length(p_snapshot->'pages') not between 1 and 4 then
        raise exception 'invalid X page count';
    end if;

    user_ids := array[author_id];
    for page in select value from jsonb_array_elements(p_snapshot->'pages') loop
        endpoint := page->>'endpoint';
        if endpoint is null or endpoint not in ('following', 'likes', 'bookmarks', 'authored')
           or endpoint = any(endpoints) or jsonb_typeof(page->'body') is distinct from 'string' then
            raise exception 'invalid X endpoint';
        end if;
        endpoints := array_append(endpoints, endpoint);
        items := coalesce(nullif((page->>'body')::jsonb->'data', 'null'::jsonb), '[]'::jsonb);
        if jsonb_typeof(items) is distinct from 'array' or jsonb_array_length(items) > 15
           or (page->>'count')::integer is distinct from jsonb_array_length(items) then
            raise exception 'invalid X item count';
        end if;
        item_count := item_count + jsonb_array_length(items);
        for item in select value from jsonb_array_elements(items) loop
            if coalesce(item->>'id', '') !~ '^[0-9]{1,25}$' then
                raise exception 'invalid X content identifier';
            end if;
            if endpoint = 'following' then
                user_ids := array_append(user_ids, item->>'id');
            else
                post_ids := array_append(post_ids, item->>'id');
                if coalesce(item->>'author_id', '') ~ '^[0-9]{1,25}$' then
                    user_ids := array_append(user_ids, item->>'author_id');
                end if;
                if coalesce(item->>'in_reply_to_user_id', '') ~ '^[0-9]{1,25}$' then
                    user_ids := array_append(user_ids, item->>'in_reply_to_user_id');
                end if;
                refs := coalesce(nullif(item->'referenced_posts', 'null'::jsonb),
                                 nullif(item->'referenced_tweets', 'null'::jsonb), '[]'::jsonb);
                if jsonb_typeof(refs) = 'array' then
                    for ref in select value from jsonb_array_elements(refs) loop
                        if coalesce(ref->>'id', '') ~ '^[0-9]{1,25}$' then
                            post_ids := array_append(post_ids, ref->>'id');
                        end if;
                    end loop;
                end if;
            end if;
        end loop;
    end loop;

    perform pg_advisory_xact_lock(490, 1);
    if exists (
        select from private.x_replay_invalidations
         where invalidated_at >= captured
           and ((kind = 'owner' and subject_id = caller::text)
                or (kind = 'post' and subject_id = any(post_ids))
                or (kind = 'x_user' and subject_id = any(user_ids)))
    ) then
        raise exception 'X snapshot is older than a deletion notice' using errcode = 'PT410';
    end if;

    insert into public.x_replay_archives (user_id, run_id, captured_at, expires_at, snapshot, x_post_ids, x_user_ids)
    values (caller, capture_id, captured, deadline, p_snapshot, post_ids, user_ids)
    on conflict (user_id) do update set
        run_id = excluded.run_id, captured_at = excluded.captured_at, expires_at = excluded.expires_at,
        snapshot = excluded.snapshot, x_post_ids = excluded.x_post_ids, x_user_ids = excluded.x_user_ids
    where public.x_replay_archives.captured_at <= excluded.captured_at;
    if not found then
        raise exception 'A newer X snapshot already exists' using errcode = 'PT409';
    end if;
    insert into public.source_connections (user_id, source, last_distilled_at, record_count)
    values (caller, 'twitter', captured, item_count)
    on conflict (user_id, source) do update
      set last_distilled_at = excluded.last_distilled_at, record_count = excluded.record_count;

    return capture_id;
end;
$$;
revoke all on function public.save_x_replay_archive(jsonb) from public, anon;
grant execute on function public.save_x_replay_archive(jsonb) to authenticated;

create function public.delete_x_replay_archive()
returns void
language plpgsql
security definer
set search_path = pg_catalog
as $$
declare
    caller uuid := auth.uid();
begin
    if caller is null then raise exception 'signed-in account required'; end if;
    perform pg_advisory_xact_lock(490, 1);
    insert into private.x_replay_invalidations (kind, subject_id, invalidated_at)
    values ('owner', caller::text, clock_timestamp())
    on conflict (kind, subject_id) do update set invalidated_at = excluded.invalidated_at;

    delete from public.x_replay_archives where user_id = caller;
    delete from public.distilled_records where user_id = caller and source in ('twitter', 'x');
    delete from public.source_connections where user_id = caller and source in ('twitter', 'x');
end;
$$;
revoke all on function public.delete_x_replay_archive() from public, anon;
grant execute on function public.delete_x_replay_archive() to authenticated;

-- The trusted compliance process can remove every affected snapshot using
-- the X IDs in a deletion, edit, or visibility-change notice.
create function public.purge_x_replay_matches(p_post_ids text[], p_user_ids text[])
returns bigint
language plpgsql
security definer
set search_path = pg_catalog
as $$
declare
    removed bigint;
begin
    perform pg_advisory_xact_lock(490, 1);
    insert into private.x_replay_invalidations (kind, subject_id, invalidated_at)
    select distinct notice.kind, notice.subject_id, statement_timestamp()
      from (
        select 'post' as kind, id as subject_id from unnest(p_post_ids) as id
        union all
        select 'x_user', id from unnest(p_user_ids) as id
      ) as notice
     where notice.subject_id ~ '^[0-9]{1,25}$'
    on conflict (kind, subject_id) do update
      set invalidated_at = greatest(private.x_replay_invalidations.invalidated_at, excluded.invalidated_at);

    delete from public.x_replay_archives
     where x_post_ids && p_post_ids or x_user_ids && p_user_ids;
    get diagnostics removed = row_count;
    return removed;
end;
$$;
revoke all on function public.purge_x_replay_matches(text[], text[]) from public, anon, authenticated;
grant execute on function public.purge_x_replay_matches(text[], text[]) to service_role;

select cron.schedule('x-replay-archive-expiry', '*/15 * * * *',
  $$delete from public.x_replay_archives where expires_at <= now();
    delete from private.x_replay_invalidations where invalidated_at < now() - interval '25 hours'$$);
