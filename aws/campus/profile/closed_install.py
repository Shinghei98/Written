"""Print one pilot-only transaction. Never connect, authorize an owner or arm a schedule."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = ("preserve_private_access", "profile", "catalogue", "archive",
         "dispatch", "admission", "stage_workers", "../dispatch/pilot_art", "digital_notebook")


def render():
    parts = ["begin;", "set local lock_timeout='3s';", "set local statement_timeout='45s';",
             """do $$ begin
    if (select count(*) from supabase_migrations.schema_migrations
         where version in ('0548','0549','0550')) <> 3
       or to_regclass('private.campus_profile_runs') is not null
       or to_regprocedure('public.profile_archive_path(uuid,text)') is not null then
        raise exception 'Expected the unmodified 0550 pilot';
    end if;
end $$;"""]
    for name in FILES:
        lines = (HERE / (name + ".sql")).read_text().splitlines()
        if lines.count("begin;") != 1 or lines.count("commit;") != 1 or lines[-1] != "commit;":
            raise ValueError(f"Unexpected transaction in {name}")
        parts.extend(["-- " + name, *lines[lines.index("begin;") + 1:-1]])
    check = (HERE / "closed_readiness.sql").read_text().strip().removesuffix(";")
    parts.extend(["""do $verify$ declare checks jsonb; begin
    select to_jsonb(q) into strict checks from (""", check, """) q;
    if exists(select from jsonb_each(checks) where value is distinct from 'true'::jsonb)
       or checks = '{}'::jsonb then
        raise exception 'Closed pilot check failed: %', checks;
    end if;
end $verify$;""", "notify pgrst,'reload schema';", "commit;"])
    return "\n".join(parts)


if __name__ == "__main__":
    print(render())
