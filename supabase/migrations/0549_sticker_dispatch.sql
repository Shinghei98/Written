-- Demand-only gateway for the AWS scheduler. No customer data or worker
-- credentials cross this boundary. Inert until a deployer installs a random
-- 256-bit secret digest and explicitly enables a short-lived admission window.
begin;
set local lock_timeout = '3s';
create table private.sticker_dispatch_config (
    singleton boolean primary key default true check(singleton),
    token_sha bytea not null check (octet_length(token_sha)=32),
    enabled_until timestamptz not null,
    pet_checked_until timestamptz,
    last_tick timestamptz
);
alter table private.sticker_dispatch_config enable row level security;
revoke all on private.sticker_dispatch_config from public, anon, authenticated, service_role;

-- The caller has only the public project key and a separate per-deployment
-- capability. No app role can supply an owner, an import, a task or a payload.
create function public.written_sticker_dispatch(p_token text)
returns jsonb language plpgsql volatile security definer set search_path='' as $$
declare
    cfg private.sticker_dispatch_config;
    now_at timestamptz:=clock_timestamp();
    pet_ready boolean;
begin
    if p_token is null or octet_length(p_token)<>64 or p_token !~ '^[a-f0-9]{64}$'
    then raise exception 'Dispatch denied' using errcode='42501'; end if;
    update private.sticker_dispatch_config
       set last_tick=now_at
     where singleton and enabled_until>now_at
       and token_sha=sha256(convert_to(p_token,'UTF8'))
    returning * into cfg;
    if not found then raise exception 'Dispatch denied' using errcode='42501'; end if;
    pet_ready:=coalesce(cfg.pet_checked_until>now_at,false);
    if pet_ready then
        insert into private.pet_art_service(until_at)
            values(least(now_at+interval '3 minutes',cfg.enabled_until,cfg.pet_checked_until))
        on conflict (id) do update set until_at=excluded.until_at;
    end if;
    return jsonb_build_object(
        'pet',pet_ready and exists(
            select from private.pet_art
             where outcome is null and attempts<3 and due_at<=now_at),
        'origin',exists(
            select from private.requested_origin_art q
            left join private.origin_art a
              on (a.style,a.country,a.city_key)=(private.origin_art_style(),q.country,q.city_key)
            where a.style is null or (a.attempts<3 and a.retry_at<=now_at)));
end;
$$;
revoke all on function public.written_sticker_dispatch(text) from public,anon,authenticated,service_role;
grant execute on function public.written_sticker_dispatch(text) to anon;

-- Keep the existing worker heartbeat for continuous deployments only.
-- A one-shot worker must not extend the dispatcher's availability after a stop.
create function private.limit_pet_admission() returns trigger
language plpgsql security definer set search_path='' as $$
declare cfg private.sticker_dispatch_config;
begin
    select * into cfg from private.sticker_dispatch_config where singleton;
    if found then
        new.until_at:=least(new.until_at,cfg.enabled_until,
            coalesce(cfg.pet_checked_until,'-infinity'::timestamptz),
            coalesce(cfg.last_tick+interval '3 minutes','-infinity'::timestamptz));
    end if;
    return new;
end;
$$;
revoke all on function private.limit_pet_admission() from public,anon,authenticated,service_role;
create trigger limit_pet_admission before insert or update on private.pet_art_service
    for each row execute function private.limit_pet_admission();
notify pgrst,'reload schema';
commit;
