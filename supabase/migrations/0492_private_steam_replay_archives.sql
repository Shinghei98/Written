-- Store the four original Steam responses independently. A run can still
-- be replayed if it finished with an error or stopped before it finalized.
create table public.steam_replay_archives (
    user_id uuid not null references public.users(id) on delete cascade,
    run_id uuid not null,
    started_at timestamptz not null default now(),
    finished_at timestamptz,
    failure text,
    primary key (user_id, run_id)
);

create table public.steam_replay_archive_pages (
    user_id uuid not null,
    run_id uuid not null,
    endpoint text not null check (endpoint in ('player_summaries', 'steam_level', 'owned_games', 'recently_played')),
    page_number bigint not null check (page_number > 0),
    raw_body text not null,
    http_status integer not null check (http_status between 200 and 599),
    primary key (user_id, run_id, endpoint, page_number),
    foreign key (user_id, run_id) references public.steam_replay_archives on delete cascade
);

alter table public.steam_replay_archives enable row level security;
alter table public.steam_replay_archive_pages enable row level security;
revoke all on public.steam_replay_archives, public.steam_replay_archive_pages from public, anon, authenticated;
grant select on public.steam_replay_archives, public.steam_replay_archive_pages to authenticated, service_role;
grant update (finished_at, failure) on public.steam_replay_archives to service_role;
grant insert on public.steam_replay_archive_pages to service_role;

create policy "owner reads Steam replay archives" on public.steam_replay_archives
    for select to authenticated using (user_id = (select auth.uid()));
create policy "owner reads Steam replay pages" on public.steam_replay_archive_pages
    for select to authenticated using (user_id = (select auth.uid()));

-- Reject a redirect or in-flight import whose consent predates disconnection.
create table private.steam_replay_disconnects (
    user_id uuid primary key references public.users(id) on delete cascade,
    disconnected_at timestamptz not null
);
revoke all on private.steam_replay_disconnects from public, anon, authenticated;

create function public.begin_steam_replay_archive(p_user_id uuid, p_run_id uuid, p_consent_at timestamptz)
returns void
language plpgsql security definer
set search_path = pg_catalog
as $$
begin
    if p_user_id is null or p_run_id is null or p_consent_at is null
       or p_consent_at > clock_timestamp() + interval '1 minute' then
        raise exception 'invalid Steam archive consent';
    end if;
    perform pg_advisory_xact_lock(hashtextextended(p_user_id::text, 492));
    if exists (
        select from private.steam_replay_disconnects
         where user_id = p_user_id and disconnected_at >= p_consent_at
    ) then
        raise exception 'Steam was disconnected' using errcode = 'PT409';
    end if;
    insert into public.steam_replay_archives (user_id, run_id) values (p_user_id, p_run_id);
end;
$$;
revoke all on function public.begin_steam_replay_archive(uuid, uuid, timestamptz) from public, anon, authenticated;
grant execute on function public.begin_steam_replay_archive(uuid, uuid, timestamptz) to service_role;

create function private.clear_steam_replay_archives(p_owner uuid)
returns void
language plpgsql security definer
set search_path = pg_catalog
as $$
begin
    perform pg_advisory_xact_lock(hashtextextended(p_owner::text, 492));
    insert into private.steam_replay_disconnects (user_id, disconnected_at)
    values (p_owner, clock_timestamp())
    on conflict (user_id) do update set disconnected_at = excluded.disconnected_at;
    delete from public.steam_replay_archives where user_id = p_owner;
end;
$$;
revoke all on function private.clear_steam_replay_archives(uuid) from public, anon, authenticated;

create function public.delete_steam_replay_archives()
returns void
language plpgsql security definer
set search_path = pg_catalog
as $$
begin
    if auth.uid() is null then raise exception 'signed-in account required'; end if;
    perform private.clear_steam_replay_archives(auth.uid());
end;
$$;
revoke all on function public.delete_steam_replay_archives() from public, anon;
grant execute on function public.delete_steam_replay_archives() to authenticated;

create function private.clear_steam_replay_on_disconnect()
returns trigger
language plpgsql security definer
set search_path = pg_catalog
as $$
begin
    -- Account deletion already cascades to the archives and disconnect marker.
    if exists (select from public.users where id = old.user_id) then
        perform private.clear_steam_replay_archives(old.user_id);
    end if;
    return old;
end;
$$;
revoke all on function private.clear_steam_replay_on_disconnect() from public, anon, authenticated;

create trigger clear_steam_replay_on_disconnect
    after delete on public.source_connections
    for each row when (old.source = 'steam')
    execute function private.clear_steam_replay_on_disconnect();
