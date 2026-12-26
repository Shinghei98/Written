-- One-time pilot preparation after 0550 and admission.sql. This does not
-- replace legacy artwork RPCs. Never enable the logins before the cutover.
-- A name collision aborts the entire transaction rather than adopting a role.
begin;
set local lock_timeout='3s';
lock table private.campus_profile_routes, private.campus_profile_runs,
           private.campus_profile_consent, private.campus_profile_dispatch,
           private.campus_profile_budget, private.sticker_dispatch_config in share mode;
do $$ begin
    -- USAGE makes every routine executable by PUBLIC reachable. Resolve
    -- legacy grants separately before introducing any worker with USAGE.
    if exists(select from pg_proc p,
              lateral aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
              where p.pronamespace='private'::regnamespace
                and a.grantee=0 and a.privilege_type='EXECUTE') then
        raise exception 'Review PUBLIC function access in private before staging workers';
    end if;
    if exists(select from private.campus_profile_routes)
       or exists(select from private.campus_profile_runs)
       or exists(select from private.campus_profile_consent)
       or exists(select from private.campus_profile_dispatch)
       or exists(select from private.campus_profile_budget)
       or exists(select from private.sticker_dispatch_config) then
        raise exception 'Worker preparation requires empty cloud routes, jobs, grants and controls';
    end if;
end $$;

create role written_profile_job nologin inherit password null;
create role written_origin nologin noinherit password null;
create role written_pet nologin noinherit password null;

grant written_profile_worker to written_profile_job;
grant usage on schema private to written_origin, written_pet;
grant execute on function private.lease_origin_art(), private.origin_ticket_current(uuid),
    private.finish_origin_art(uuid,text,bytea), private.fail_origin_art(uuid) to written_origin;
grant execute on function private.lease_pet_art(), private.pet_ticket_current(uuid),
    private.finish_pet_art(uuid,text,bytea) to written_pet;

-- A misconfigured baseline must roll back all three roles and grants.
do $$
declare w record;
begin
    for w in select * from pg_roles
             where rolname in ('written_profile_worker','written_profile_job','written_origin','written_pet')
    loop
        if w.rolcanlogin or w.rolsuper or w.rolbypassrls or w.rolcreaterole or w.rolcreatedb
           or w.rolreplication or (w.rolname in ('written_origin','written_pet') and w.rolinherit)
           or not has_schema_privilege(w.oid,'private','usage')
           or has_schema_privilege(w.oid,'private','create')
           or exists(select from pg_auth_members m where m.member=w.oid and
                (w.rolname<>'written_profile_job' or m.roleid<>'written_profile_worker'::regrole or m.admin_option))
           or exists(select from pg_class c where c.relkind in ('r','v','m','p','f')
                and (c.relnamespace in ('private'::regnamespace,'semantic_private'::regnamespace)
                     or c.oid in ('public.source_connections'::regclass,'public.distilled_records'::regclass,
                                  'public.device_tokens'::regclass,'storage.objects'::regclass,'auth.users'::regclass))
                and (has_any_column_privilege(w.oid,c.oid,'select,insert,update,references')
                     or has_table_privilege(w.oid,c.oid,'delete,truncate,trigger')))
        then raise exception 'Unexpected privileges for %',w.rolname; end if;
        if has_function_privilege(w.oid,'private.campus_profile_take(text)','execute')
                 <> (w.rolname in ('written_profile_worker','written_profile_job'))
           or has_function_privilege(w.oid,'private.lease_pet_art()','execute') <> (w.rolname='written_pet')
           or has_function_privilege(w.oid,'private.lease_origin_art()','execute') <> (w.rolname='written_origin')
        then raise exception 'Worker lease permissions do not match %',w.rolname; end if;
    end loop;
end $$;
commit;
