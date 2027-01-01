"""Produce a transaction checking student ACLs and preserving existing Written routes."""
import argparse
from student_overlay import render

ORIGINAL = """
select md5(string_agg(item, E'\\n' order by item)) from (
  select concat_ws('|','rpc',p.oid,p.prosrc,p.proacl,p.proconfig,p.prosecdef,p.proowner) item
    from pg_proc p join pg_namespace n on p.pronamespace=n.oid
    where n.nspname in ('private','api','public') and left(p.proname,8)<>'student_'
  union all
  select concat_ws('|','relation',c.oid,c.relacl,c.relrowsecurity,c.relowner,
     case when relkind='v' then pg_get_viewdef(c.oid) end)
    from pg_class c join pg_namespace n on c.relnamespace=n.oid
    where n.nspname in ('private','api','public') and left(c.relname,8)<>'student_'
  union all
  select concat_ws('|','trigger',t.oid,t.tgenabled,pg_get_triggerdef(t.oid))
    from pg_trigger t join pg_class c on c.oid=t.tgrelid join pg_namespace n on n.oid=c.relnamespace
    where n.nspname in ('private','api','public') and not t.tgisinternal
) current_objects
"""


def checked_install(*, apply=False):
    original = render().strip()
    assert original.count("set local search_path = pg_catalog;") == 1
    capture = """set local search_path = pg_catalog;
do $target$ begin
  if to_regnamespace('student_private') is not null or to_regrole('written_student_job') is not null
     or to_regprocedure('api.campus_anchors_status(text)') is null
     or exists(select from private.campus_profile_runs where state in ('queued','running'))
     or exists(select from private.campus_nova_rehearsal where enabled and ends>now())
  then raise exception 'Expected inactive Written rehearsal and new student target'; end if;
end $target$;
create temp table verified_shared_objects on commit drop as select (""" + ORIGINAL + """) as fingerprint;"""
    original = original.replace("set local search_path = pg_catalog;", capture)
    end = "notify pgrst,'reload schema';\ncommit;"
    assert original.endswith(end) and original.startswith("begin;")
    guard = """
do $check_student$
begin
    if (select fingerprint from pg_temp.verified_shared_objects) is distinct from (""" + ORIGINAL + """)
       then raise exception 'Shared application objects changed'; end if;
end $check_student$;
"""
    return original[:-len(end)] + guard + (end if apply else "rollback;")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Emit commit instead of rollback.")
    print(checked_install(**vars(parser.parse_args())))
