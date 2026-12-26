-- Synthetic data only. Operator functions run as the caller, with no external grants.
do $$ begin
    if to_regclass('written_campus.jobs') is null or exists(select from auth.users)
       or exists(select from storage.objects) or to_regclass('private.personality_jobs') is not null
    then raise exception 'Expected the isolated campus replay database'; end if;
end $$;

create role written_sticker_pet nologin noinherit nocreatedb nocreaterole connection limit 2;
create role written_sticker_origin nologin noinherit nocreatedb nocreaterole connection limit 2;

create table written_campus.sticker_jobs (
    job uuid primary key,
    lane text not null check (lane in ('pet','origin')),
    mode text not null check (mode in ('fixture','live')),
    created timestamptz not null default clock_timestamp(),
    started timestamptz,
    ticket uuid unique,
    expires timestamptz,
    finished timestamptz,
    png bytea,
    check ((ticket is null)=(expires is null)),
    check ((finished is null)=(png is null)),
    check (finished is null or (started is not null and ticket is null))
);
alter table written_campus.sticker_jobs enable row level security;
revoke all on written_campus.sticker_jobs from public,anon,authenticated,service_role,
    written_campus_runner,written_sticker_pet,written_sticker_origin;

-- Open a unique job once. The password is returned only to the provisioning process,
-- never in the migration, a task definition, a table or the worker logs.
create function written_campus.sticker_open(p_job uuid, p_lane text, p_mode text) returns text
language plpgsql security invoker set search_path='' as $$
declare
    login_name text := 'written_sticker_' || p_lane;
    pw text := replace(gen_random_uuid()::text || gen_random_uuid()::text,'-','');
begin
    if p_lane is null or p_lane not in ('pet','origin') or exists(select from auth.users)
       or exists(select from storage.objects) or
       not exists(select from pg_roles where rolname=login_name and not rolcanlogin)
    then raise exception 'Wrong project, lane or role state'; end if;
    insert into written_campus.sticker_jobs(job,lane,mode) values(p_job,p_lane,p_mode);
    execute format('alter role %I login password %L valid until %L',login_name,pw,
                   clock_timestamp()+interval '30 minutes');
    return pw;
end $$;

create function written_campus.sticker_close(p_job uuid) returns void
language plpgsql security invoker set search_path='' as $$
declare
    picked written_campus.sticker_jobs;
begin
    select * into strict picked from written_campus.sticker_jobs where job=p_job for update;
    if exists(select from written_campus.sticker_jobs where lane=picked.lane and created>picked.created)
    then raise exception 'Newer job exists'; end if;
    execute format('alter role %I nologin password null','written_sticker_' || picked.lane);
    update written_campus.sticker_jobs set ticket=null, expires=null,
        started=coalesce(started,clock_timestamp()) where job=p_job;
end $$;

-- No reclaim, even on expiry. An ambiguous provider outcome needs manual review.
create function written_campus.sticker_take(p_job uuid,p_mode text) returns uuid
language sql security definer set search_path='' as $$
    update written_campus.sticker_jobs j
       set started=clock_timestamp(),ticket=gen_random_uuid(),expires=clock_timestamp()+interval '15 minutes'
     where job=p_job and mode=p_mode and session_user::text=('written_sticker_'||j.lane)
       and started is null and finished is null and created>clock_timestamp()-interval '12 minutes'
     returning ticket
$$;

create function written_campus.sticker_current(p_job uuid,p_ticket uuid) returns boolean
language sql security definer set search_path='' as $$
    select exists(select from written_campus.sticker_jobs j where job=p_job and ticket=p_ticket
        and session_user::text=('written_sticker_'||j.lane)
        and finished is null and expires>clock_timestamp())
$$;

create function written_campus.sticker_save(p_job uuid,p_ticket uuid,p_png bytea) returns boolean
language plpgsql security definer set search_path='' as $$
begin
    update written_campus.sticker_jobs j
       set finished=clock_timestamp(),png=p_png,ticket=null,expires=null
     where job=p_job and ticket=p_ticket and session_user::text=('written_sticker_'||j.lane)
       and expires>clock_timestamp() and finished is null
       and octet_length(p_png) between 67 and 1048576
       and substring(p_png from 1 for 16)=decode('89504e470d0a1a0a0000000d49484452','hex')
       and substring(p_png from 17 for 10)=decode(case when j.lane='pet'
            then '00000200000002000806' else '00000180000002400806' end,'hex');
    return found;
end $$;

revoke all on function written_campus.sticker_open(uuid,text,text),written_campus.sticker_close(uuid),
    written_campus.sticker_take(uuid,text),written_campus.sticker_current(uuid,uuid),
    written_campus.sticker_save(uuid,uuid,bytea) from public,anon,authenticated,service_role,written_campus_runner,
    written_sticker_pet,written_sticker_origin;
grant usage on schema written_campus to written_sticker_pet,written_sticker_origin;
grant execute on function written_campus.sticker_take(uuid,text),written_campus.sticker_current(uuid,uuid),
    written_campus.sticker_save(uuid,uuid,bytea) to written_sticker_pet,written_sticker_origin;
