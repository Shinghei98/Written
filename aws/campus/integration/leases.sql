-- Rehearsal only. Do not migrate the pilot. Routing also needs an updated pilot
-- selector before a shared database could ever accept two worker populations.
do $$ begin
    if current_setting('written.integration',true) is distinct from 'disposable'
       or current_database() <> 'written_rehearsal' then
        raise exception 'A disposable staging database is required';
    end if;
end $$;

create role written_inference_check nologin;
create schema dispatch;
revoke all on schema dispatch from public;
grant usage on schema dispatch to written_inference_check;

-- A route is explicit for exactly one revision. A changed or deleted job cannot
-- inherit an old grant. All claim and commit paths lock the job before the route.
create table dispatch.routes (
    owner uuid primary key references private.personality_jobs(user_id) on delete cascade,
    import_id uuid not null,
    revision text not null,
    attempt integer not null default 0 check (attempt between 0 and 3),
    token uuid unique,
    expires timestamptz,
    check ((token is null) = (expires is null))
);
create function dispatch.reset_route() returns trigger language plpgsql
    security definer set search_path = '' as $$
begin
    delete from dispatch.routes where owner=old.user_id;
    return new;
end $$;
create trigger revoke_route after update of import_id,revision,completed_at on private.personality_jobs
    for each row when ((old.import_id,old.revision) is distinct from (new.import_id,new.revision)
                       or new.completed_at is not null) execute function dispatch.reset_route();

create function dispatch.take()
returns table(owner uuid, import_id uuid, revision text, token uuid, attempt integer)
language sql security definer set search_path = '' as $$
    with candidate as materialized (
        select j.user_id from private.personality_jobs j
        join dispatch.routes r on (j.user_id,j.import_id,j.revision)=(r.owner,r.import_id,r.revision)
        where j.completed_at is null and j.ready_at <= statement_timestamp()
          and (r.expires is null or r.expires <= statement_timestamp()) and r.attempt < 3
          and j.revision = private.personality_revision(j.user_id)
        order by j.ready_at,j.user_id limit 1 for update of j,r skip locked
    )
    update dispatch.routes r set token=gen_random_uuid(),attempt=r.attempt+1,
        expires=clock_timestamp()+interval '120 seconds'
    from candidate c where r.owner=c.user_id
    returning r.owner,r.import_id,r.revision,r.token,r.attempt
$$;

-- A successful call locks both rows until commit. Use the same transaction
-- as the receipt and report so an expired worker can never overwrite a retry.
create function dispatch.guard(p_owner uuid,p_import uuid,p_rev text,p_ticket uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
    perform from private.personality_jobs j where (j.user_id,j.import_id,j.revision)
        =(p_owner,p_import,p_rev) and j.completed_at is null for update;
    if not found or private.personality_revision(p_owner) is distinct from p_rev then
        return false;
    end if;
    update dispatch.routes r set expires=clock_timestamp()+interval '120 seconds'
    where (r.owner,r.import_id,r.revision,r.token)=(p_owner,p_import,p_rev,p_ticket)
      and r.expires > clock_timestamp();
    return found;
end $$;

revoke all on all functions in schema dispatch from public;
grant execute on function dispatch.take(), dispatch.guard(uuid,uuid,text,uuid) to written_inference_check;
