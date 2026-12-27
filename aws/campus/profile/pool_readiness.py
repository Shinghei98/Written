"""Print a read-only snapshot for an installed, inactive profile pool.

Require a successful query and every flag true. A missing required table
fails the query. Continue to use closed_readiness.sql before pool installation.
"""
from pathlib import Path


# Extend only the two existing execution allowlists. The ten checks still run
# against the real worker roles and tables, including any unexpected grants.
def render():
    base = Path(__file__).with_name("closed_readiness.sql").read_text().strip().removesuffix(";")
    for anchor, extra in (
        ("values ('profile','private.campus_profile_take(text)'::regprocedure)",
         "('profile',to_regprocedure('private.campus_profile_pool_take(uuid)'))"),
        ("('anon','public.written_profile_heartbeat(text)'::regprocedure)",
         "('anon',to_regprocedure('public.written_profile_pool_dispatch(text,uuid,integer,integer)'))"),
    ):
        if base.count(anchor) != 1:
            raise ValueError("Review the closed readiness allowlists before checking the pool")
        base = base.replace(anchor, anchor + ",\n           " + extra)
    return f"""with baseline as (
{base}
), routines(signature,consumer,definer) as (
    values ('private.campus_profile_pool_take(uuid)','written_profile_worker',true),
           ('public.written_profile_pool_dispatch(text,uuid,integer,integer)','anon',true),
           ('private.campus_profile_take(text)','written_profile_worker',true),
           ('public.written_profile_dispatch(text)','anon',true),
           ('public.written_profile_heartbeat(text)','anon',true),
           ('private.campus_profile_take_once(text)',null,true),
           ('private.written_profile_dispatch(text)',null,true),
           ('private.written_profile_heartbeat(text)',null,true),
           ('private.campus_profile_pool_admit()',null,true),
           ('private.campus_profile_pool_cutoff()',null,true),
           ('private.spend_profile()',null,true),
           ('private.spend_art()',null,true),
           ('private.spend_month()',null,false),
           ('private.spend_city(text,text,text)',null,false),
           ('private.spend_quote(date,text,uuid,bytea,integer)',null,false),
           ('private.spend_reserve(text,uuid,bytea,bytea,integer)',null,false),
           ('private.spend_current(text,bytea)',null,false),
           ('private.spend_sponsor(text,text,text)',null,false),
           ('private.spend_settle(uuid,bigint,uuid)',null,false)
), controls as (
    select * from pg_class where relnamespace='private'::regnamespace and relname in
        ('campus_profile_pool','campus_spend_lane','campus_spend_month','campus_spend_ledger')
), gates(rel,name,fn,kind) as (
    -- pg_trigger.tgtype 7 is row BEFORE INSERT, 21 is row AFTER INSERT OR UPDATE,
    -- and 31 is row BEFORE INSERT OR DELETE OR UPDATE.
    values ('private.campus_profile_runs','campus_profile_pool_admit','private.campus_profile_pool_admit()',7),
           ('private.campus_profile_pool','campus_profile_pool_cutoff','private.campus_profile_pool_cutoff()',31),
           ('private.campus_profile_runs','spend_profile','private.spend_profile()',21),
           ('private.pet_art','spend_pet','private.spend_art()',21),
           ('private.origin_art','spend_origin','private.spend_art()',21)
)
select baseline.*,
    not exists(
        select from routines r left join pg_proc p on p.oid=to_regprocedure(r.signature)
         where p.oid is null or p.prosecdef<>r.definer or p.proowner<>'postgres'::regrole
            or not coalesce('search_path=""'=any(p.proconfig),false)
            or exists(select from pg_proc other where other.pronamespace=p.pronamespace
                       and other.proname=p.proname and other.oid<>p.oid)
            or exists(select from aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                       where a.grantee<>p.proowner
                         and (a.grantee is distinct from to_regrole(r.consumer) or a.is_grantable))
            or (r.consumer is not null and not exists(
                 select from aclexplode(p.proacl) a where a.grantee=to_regrole(r.consumer)))
    ) as pool_routines_exact,
    (select count(*)=4 and bool_and(relkind='r' and relrowsecurity and relowner='postgres'::regrole)
       from controls)
       and not exists(select from controls c, lateral aclexplode(c.relacl) a where a.grantee<>c.relowner)
       and not exists(select from controls c join pg_attribute t on t.attrelid=c.oid,
                       lateral aclexplode(t.attacl) a where a.grantee<>c.relowner)
       and not exists(select from controls c join pg_policy p on p.polrelid=c.oid)
       as pool_tables_private,
    not exists(select from gates g where not exists(
        select from pg_trigger t where t.tgrelid=to_regclass(g.rel) and t.tgname=g.name
        and t.tgfoid=to_regprocedure(g.fn) and t.tgenabled='O' and t.tgtype=g.kind))
       as pool_gates_installed,
    not exists(select from private.campus_profile_pool) as pool_empty,
    not exists(select from private.campus_spend_month where enabled)
       and not exists(select from private.campus_spend_lane where enabled)
       and not exists(select from private.campus_spend_ledger where actual is null)
       as spending_closed
from baseline;"""


if __name__ == "__main__":
    print(render())
