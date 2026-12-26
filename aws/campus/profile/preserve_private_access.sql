-- Pilot only, before any worker receives USAGE. Keep existing callers of
-- six older PUBLIC routines, without handing them to future worker roles.
-- In particular, phone_digits also runs inside an index on public.users.
begin;
set local lock_timeout='3s';
do $preserve$
declare
    f regprocedure;
    eligible name[];
    caller name;
begin
    if exists (select from pg_roles where rolname in
            ('written_profile_worker','written_profile_job','written_origin','written_pet')) then
        raise exception 'Run private access preparation before creating worker roles';
    end if;
    foreach f in array array[
        'private.notify(uuid,text,text,text,text,uuid,text,text,integer)'::regprocedure,
        'private.gender_key(text)'::regprocedure,
        'private.revoke_likes_on_block()'::regprocedure,
        'private.refuse_blocked_like()'::regprocedure,
        'private.refuse_blocked_message()'::regprocedure,
        'private.phone_digits(text)'::regprocedure
    ] loop
        if not exists (select from pg_proc p,
            lateral aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
            where p.oid=f and a.grantee=0 and a.privilege_type='EXECUTE') then
            continue;
        end if;
        select array(select r.rolname from pg_roles r
                      where not r.rolsuper and has_function_privilege(r.oid,f,'EXECUTE')
                        and (has_schema_privilege(r.oid,'private','USAGE')
                             or (f='private.phone_digits(text)'::regprocedure
                                 and has_any_column_privilege(r.oid,'public.users','INSERT,UPDATE'))))
          into eligible;
        execute format('revoke execute on function %s from public',f);
        foreach caller in array eligible loop
            if not has_function_privilege(caller,f,'EXECUTE') then
                execute format('grant execute on function %s to %I',f,caller);
            end if;
        end loop;
        if exists (select from unnest(eligible) c where not has_function_privilege(c,f,'EXECUTE')) then
            raise exception 'Existing caller lost execute on %',f;
        end if;
    end loop;
end $preserve$;
commit;
