-- Disconnect imported data together with its private and replay material.
begin;
set local lock_timeout = '3s';

create function api.disconnect_all(p_expected_owner uuid)
returns void
language plpgsql security invoker
set search_path = pg_catalog
as $$
declare
    owner_id uuid := auth.uid();
    steam_disconnected boolean;
    twitch_disconnected boolean;
begin
    if owner_id is null or owner_id is distinct from p_expected_owner then
        raise exception 'Disconnect request does not match the signed-in account' using errcode = '42501';
    end if;

    -- X can have an unfinished archive even without a connection. Its eraser
    -- fences outstanding uploads before deleting X records and connections.
    perform public.delete_x_replay_archive();

    delete from public.distilled_records
    where user_id = owner_id and source <> 'user';

    with removed as (
        delete from public.source_connections
        where user_id = owner_id and source <> 'user'
        returning source
    )
    select coalesce(bool_or(source = 'steam'), false),
           coalesce(bool_or(source = 'twitch'), false)
    into steam_disconnected, twitch_disconnected
    from removed;

    -- The delete triggers already erase and fence connected archives.
    -- Apply the same cleanup when a source had no connection row to delete.
    if not steam_disconnected then
        perform public.delete_steam_replay_archives();
    end if;
    if not twitch_disconnected then
        perform public.delete_twitch_replay_archives();
    end if;

    perform api.forget_distillation();

    delete from public.health_signals where user_id = owner_id;
    delete from public.health_sports where user_id = owner_id;
end;
$$;

revoke all on function api.disconnect_all(uuid) from public, anon, authenticated, service_role;
grant execute on function api.disconnect_all(uuid) to authenticated;

commit;
