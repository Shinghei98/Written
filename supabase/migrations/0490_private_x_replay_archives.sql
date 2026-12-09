-- Store each X response separately so a large or interrupted capture can be replayed.
-- A run without a report contains the pages already saved from an interrupted import.
create table public.x_replay_archives (
    user_id uuid primary key references public.users(id) on delete cascade,
    run_id uuid not null,
    captured_at timestamptz not null,
    expires_at timestamptz not null,
    account_id text not null,
    username text not null,
    report jsonb,
    unique (user_id, run_id)
);

create table public.x_replay_archive_pages (
    user_id uuid not null,
    run_id uuid not null,
    endpoint text not null check (endpoint in ('following', 'likes', 'bookmarks', 'authored')),
    page_number integer not null check (page_number > 0),
    item_count integer not null check (item_count >= 0),
    raw_body text not null,
    x_post_ids text[] not null,
    x_user_ids text[] not null,
    primary key (user_id, run_id, endpoint, page_number),
    foreign key (user_id, run_id) references public.x_replay_archives (user_id, run_id) on delete cascade
);

alter table public.x_replay_archives enable row level security;
alter table public.x_replay_archive_pages enable row level security;
revoke all on public.x_replay_archives, public.x_replay_archive_pages from public, anon, authenticated;
grant select on public.x_replay_archives, public.x_replay_archive_pages to authenticated;
create policy "owner reads current X replay archive" on public.x_replay_archives
    for select to authenticated
    using (user_id = (select auth.uid()) and expires_at > now());
create policy "owner reads current X replay pages" on public.x_replay_archive_pages
    for select to authenticated
    using (user_id = (select auth.uid()) and exists (
        select from public.x_replay_archives as archive
         where archive.user_id = x_replay_archive_pages.user_id and archive.run_id = x_replay_archive_pages.run_id
           and archive.expires_at > now()
    ));

create index x_replay_expiry on public.x_replay_archives (expires_at);
create index x_replay_post_ids on public.x_replay_archive_pages using gin (x_post_ids);
create index x_replay_user_ids on public.x_replay_archive_pages using gin (x_user_ids);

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
    kind text not null check (kind in ('post', 'x_user', 'owner', 'run')),
    subject_id text not null,
    invalidated_at timestamptz not null default now(),
    primary key (kind, subject_id)
);
revoke all on private.x_replay_invalidations from public, anon, authenticated;

create function public.ingest_x_replay_entry(p_entry jsonb)
returns void
language plpgsql
security definer
set search_path = pg_catalog
as $$
declare
    caller uuid := auth.uid();
    capture jsonb := p_entry->'capture';
    capture_id uuid := (capture->>'runID')::uuid;
    captured timestamptz := (capture->>'capturedAt')::timestamptz;
    deadline timestamptz := captured + interval '23 hours';
    account text := capture->>'accountID';
    handle text := capture->>'username';
    page jsonb := p_entry->'page';
    manifest jsonb := p_entry->'report';
    has_page boolean := coalesce(jsonb_typeof(page) = 'object', false);
    has_report boolean := coalesce(jsonb_typeof(manifest) = 'object', false);
    source_endpoint text;
    page_index integer;
    page_body text;
    response jsonb;
    items jsonb;
    item_count integer;
    post_ids text[] := '{}';
    user_ids text[] := array[account];
    latest public.x_replay_archives%rowtype;
    outcome jsonb;
    endpoints text[] := '{}';
    observed record;
    captured_items integer := 0;
begin
    perform public.assert_x_replay_available();
    if capture_id is null or captured is null or captured > now() + interval '1 minute'
       or coalesce(account, '') !~ '^[0-9]{1,25}$'
       or coalesce(handle, '') = ''
       or has_page = has_report then
        raise exception 'invalid X archive entry';
    end if;
    if deadline <= now() then
        raise exception 'X archive expired' using errcode = 'PT410';
    end if;

    if has_page then
        source_endpoint := page->>'endpoint';
        page_index := (page->>'number')::integer;
        page_body := page->>'body';
        if source_endpoint is null or source_endpoint not in ('following', 'likes', 'bookmarks', 'authored')
           or page_index is null or page_index < 1
           or jsonb_typeof(page->'body') is distinct from 'string' then
            raise exception 'invalid X archive page';
        end if;
        response := page_body::jsonb;
        items := coalesce(nullif(response->'data', 'null'::jsonb), '[]'::jsonb);
        if jsonb_typeof(response) is distinct from 'object'
           or jsonb_typeof(items) is distinct from 'array' then
            raise exception 'invalid X response';
        end if;
        item_count := jsonb_array_length(items);
        if (page->>'count')::integer is distinct from item_count
           or exists (select from jsonb_array_elements(items) as item where coalesce(item->>'id', '') !~ '^[0-9]{1,25}$') then
            raise exception 'invalid X item count or ID';
        end if;

        if source_endpoint = 'following' then
            user_ids := user_ids || array(select item->>'id' from jsonb_array_elements(items) as item);
        else
            post_ids := array(
                select distinct value #>> '{}' from (
                    select jsonb_path_query(items, '$[*].id') as value
                    union all select jsonb_path_query(items, '$[*].referenced_posts[*].id')
                    union all select jsonb_path_query(items, '$[*].referenced_tweets[*].id')
                    union all select jsonb_path_query(items, '$[*].edit_history_post_ids[*]')
                    union all select jsonb_path_query(items, '$[*].edit_history_tweet_ids[*]')
                    union all select jsonb_path_query(items, '$[*].conversation_id')
                    union all select jsonb_path_query(items, '$[*].attachments.media_source_tweet_id[*]')
                ) as ids where value #>> '{}' ~ '^[0-9]{1,25}$'
            );
            user_ids := user_ids || array(
                select distinct value #>> '{}' from (
                    select jsonb_path_query(items, '$[*].author_id') as value
                    union all select jsonb_path_query(items, '$[*].in_reply_to_user_id')
                ) as ids where value #>> '{}' ~ '^[0-9]{1,25}$'
            );
        end if;
    end if;

    perform pg_advisory_xact_lock(490, 1);
    if exists (
        select from private.x_replay_invalidations
         where invalidated_at >= captured
           and ((kind = 'owner' and subject_id = caller::text)
                or (kind = 'run' and subject_id = capture_id::text)
                or (kind = 'post' and subject_id = any(post_ids))
                or (kind = 'x_user' and subject_id = any(user_ids)))
    ) then
        raise exception 'X archive is older than a deletion notice' using errcode = 'PT410';
    end if;

    select * into latest from public.x_replay_archives where user_id = caller;
    if latest.run_id = capture_id then
        if latest.captured_at <> captured or latest.account_id <> account or latest.username <> handle then
            raise exception 'X archive identity changed';
        end if;
    else
        if latest.captured_at >= captured then
            raise exception 'A newer X archive already exists' using errcode = 'PT409';
        end if;
        if page_index is null then
            raise exception 'X pages must be saved before the report';
        end if;
        if latest.run_id is not null then
            insert into private.x_replay_invalidations (kind, subject_id)
            values ('run', latest.run_id::text) on conflict do nothing;
            delete from public.x_replay_archives where user_id = caller;
        end if;
        insert into public.x_replay_archives (user_id, run_id, captured_at, expires_at, account_id, username)
        values (caller, capture_id, captured, deadline, account, handle);
        insert into public.source_connections (user_id, source, last_distilled_at, record_count)
        values (caller, 'twitter', captured, 0)
        on conflict (user_id, source) do nothing;
    end if;

    if page_index is not null then
        if latest.report is not null and latest.run_id = capture_id and not exists (
            select from public.x_replay_archive_pages
            where user_id = caller and run_id = capture_id and endpoint = source_endpoint and page_number = page_index
        ) then
            raise exception 'X archive already finalized';
        end if;
        insert into public.x_replay_archive_pages (user_id, run_id, endpoint, page_number, item_count, raw_body, x_post_ids, x_user_ids)
        values (caller, capture_id, source_endpoint, page_index, item_count, page_body, post_ids, user_ids)
        on conflict (user_id, run_id, endpoint, page_number) do nothing;
        if not found and not exists (
            select from public.x_replay_archive_pages as p
            where p.user_id = caller and p.run_id = capture_id and p.endpoint = source_endpoint
              and p.page_number = page_index and p.raw_body = page_body
        ) then
            raise exception 'X archive page contents changed';
        end if;
        return;
    end if;

    if jsonb_typeof(manifest->'outcomes') is distinct from 'array'
       or jsonb_array_length(manifest->'outcomes') <> 4 then
        raise exception 'invalid X archive report';
    end if;
    if latest.report is not null and latest.report <> manifest then
        raise exception 'X archive report changed';
    end if;
    for outcome in select value from jsonb_array_elements(manifest->'outcomes') loop
        source_endpoint := outcome->>'endpoint';
        if source_endpoint is null or source_endpoint not in ('following', 'likes', 'bookmarks', 'authored')
           or source_endpoint = any(endpoints)
           or jsonb_typeof(outcome->'reasons') is distinct from 'array' then
            raise exception 'invalid X archive outcome';
        end if;
        endpoints := array_append(endpoints, source_endpoint);
        select count(*) as pages, coalesce(sum(p.item_count), 0) as items,
               coalesce(max(p.page_number), 0) as last_page,
               coalesce(max(p.page_number) filter (
                   where coalesce(p.raw_body::jsonb#>>'{meta,next_token}', '') = ''
               ), 0) as terminal_page
          into observed
          from public.x_replay_archive_pages as p
         where p.user_id = caller and p.run_id = capture_id and p.endpoint = source_endpoint;
        if observed.pages is distinct from (outcome->>'pages')::integer
           or observed.items is distinct from (outcome->>'items')::integer
           or observed.pages <> observed.last_page
           or (jsonb_array_length(outcome->'reasons') = 0
               and (observed.pages = 0 or observed.terminal_page <> observed.last_page)) then
            raise exception 'X archive report does not match saved pages';
        end if;
        captured_items := captured_items + observed.items;
    end loop;

    update public.x_replay_archives set report = manifest where user_id = caller;
    insert into public.source_connections (user_id, source, last_distilled_at, record_count)
    values (caller, 'twitter', captured, captured_items)
    on conflict (user_id, source) do update
      set last_distilled_at = excluded.last_distilled_at, record_count = excluded.record_count;
end;
$$;
revoke all on function public.ingest_x_replay_entry(jsonb) from public, anon;
grant execute on function public.ingest_x_replay_entry(jsonb) to authenticated;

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

    with purged as (
        delete from public.x_replay_archives as archive
         where archive.account_id = any(p_user_ids) or exists (
             select from public.x_replay_archive_pages as page
              where page.user_id = archive.user_id and page.run_id = archive.run_id
                and (page.x_post_ids && p_post_ids or page.x_user_ids && p_user_ids)
         )
        returning archive.run_id
    ), invalidated as (
        insert into private.x_replay_invalidations (kind, subject_id)
        select 'run', run_id::text from purged
        on conflict (kind, subject_id) do nothing
    )
    select count(*) into removed from purged;
    return removed;
end;
$$;
revoke all on function public.purge_x_replay_matches(text[], text[]) from public, anon, authenticated;
grant execute on function public.purge_x_replay_matches(text[], text[]) to service_role;

select cron.schedule('x-replay-archive-expiry', '*/15 * * * *',
  $$delete from public.x_replay_archives where expires_at <= now();
    delete from private.x_replay_invalidations where invalidated_at < now() - interval '25 hours'$$);
