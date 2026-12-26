-- Apply after sticker_preview.sql on the empty, isolated synthetic replay project only.
do $$ begin
    if to_regclass('written_campus.sticker_jobs') is null or exists(select from auth.users)
       or exists(select from storage.objects) or to_regclass('private.personality_jobs') is not null
       or exists(select from pg_roles where rolname in ('written_sticker_pet','written_sticker_origin') and rolcanlogin)
       or exists(select from pg_stat_activity where usename in ('written_sticker_pet','written_sticker_origin'))
    then raise exception 'Expected idle campus replay database'; end if;
end $$;

-- The retained, non-user control is uploaded in parts by the replay operator.
-- A job must explicitly opt in, then hold a current origin lease to read it.
create table written_campus.sticker_control (
    part smallint primary key check (part between 0 and 63),
    payload bytea not null check (octet_length(payload) between 1 and 400000)
);
alter table written_campus.sticker_control enable row level security;
revoke all on written_campus.sticker_control from public,anon,authenticated,service_role,
    written_campus_runner,written_sticker_pet,written_sticker_origin;

create function written_campus.sticker_review_source(p_job uuid,p_ticket uuid) returns bytea
language sql security definer set search_path='' as $$
    select string_agg(payload,''::bytea order by part)
    from written_campus.sticker_control
    where session_user='written_sticker_origin'
        and written_campus.sticker_current(p_job,p_ticket)
        and exists(select from written_campus.sticker_jobs where job=p_job and mode='live')
    having sha256(string_agg(payload,''::bytea order by part)) =
        decode('569d11c49ed97d19613fa0018046eb3a21e583f958f94b98c722e66aca646536','hex')
$$;
revoke all on function written_campus.sticker_review_source(uuid,uuid)
    from public,anon,authenticated,service_role,written_campus_runner,written_sticker_pet;
grant execute on function written_campus.sticker_review_source(uuid,uuid) to written_sticker_origin;

-- Serialize by lane. Never rotate a login while the pool still owns a backend.
create or replace function written_campus.sticker_open(p_job uuid, p_lane text, p_mode text) returns text
language plpgsql security invoker set search_path='' as $$
declare
    login_name text := 'written_sticker_' || p_lane;
    pw text := replace(gen_random_uuid()::text || gen_random_uuid()::text,'-','');
begin
    perform pg_advisory_xact_lock(hashtext('written_campus'),hashtext(login_name));
    if p_lane is null or p_lane not in ('pet','origin') or exists(select from auth.users)
       or exists(select from storage.objects) or exists(select from pg_stat_activity where usename=login_name)
       or not exists(select from pg_roles where rolname=login_name and not rolcanlogin)
    then raise exception 'Wrong project, lane or role state'; end if;
    insert into written_campus.sticker_jobs(job,lane,mode) values(p_job,p_lane,p_mode);
    execute format('alter role %I login password %L valid until %L',login_name,pw,
                   clock_timestamp()+interval '30 minutes');
    return pw;
end $$;

-- Only after the task has stopped. Invalidate the ticket immediately, even
-- when pooled sessions are draining. The operator polls until this returns true.
create function written_campus.sticker_drain(p_job uuid) returns boolean
language plpgsql security invoker set search_path='' as $$
declare
    picked written_campus.sticker_jobs;
    login_name text;
begin
    select * into strict picked from written_campus.sticker_jobs where job=p_job;
    login_name := 'written_sticker_' || picked.lane;
    perform pg_advisory_xact_lock(hashtext('written_campus'),hashtext(login_name));
    if exists(select from written_campus.sticker_jobs where lane=picked.lane and created>picked.created)
    then raise exception 'Newer job exists'; end if;
    update written_campus.sticker_jobs set ticket=null,expires=null,
        started=coalesce(started,clock_timestamp()) where job=p_job;
    return not exists(select from pg_stat_activity where usename=login_name);
end $$;
revoke all on function written_campus.sticker_drain(uuid) from public,anon,authenticated,service_role,
    written_campus_runner,written_sticker_pet,written_sticker_origin;

create or replace function written_campus.sticker_close(p_job uuid) returns void
language plpgsql security invoker set search_path='' as $$
declare login_name text;
begin
    if not written_campus.sticker_drain(p_job) then
        raise exception 'Waiting for pool to drain. Retry after disconnect.';
    end if;
    select 'written_sticker_' || lane into strict login_name from written_campus.sticker_jobs where job=p_job;
    execute format('alter role %I nologin password null',login_name);
end $$;
