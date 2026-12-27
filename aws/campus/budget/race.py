"""Contend for the final reservation in a fresh local database. No URL or provider."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path

from rehearse_admission import SESSIONS, app, burst, check, fixture, local_database, transaction
from test_fixture import MIGRATIONS


HERE = Path(__file__).resolve().parent


async def run(options):
    async with local_database(options) as pool:
        async def sql(script):
            session = await pool.get()
            try:
                return await session(script)
            finally:
                pool.put_nowait(session)

        sessions = pool.qsize()
        check(sessions, 1 if options.pglite else SESSIONS, "sessions")
        token, scripts = fixture()
        major = await sql("select current_setting('server_version_num')::integer/10000 as v")
        if major == 16:
            # Same adaptation as rehearse_admission. No city names in this test.
            check(scripts[0].count("pg_catalog.pg_c_utf8"), 2, "0547 collation references")
            scripts[0] = scripts[0].replace("pg_catalog.pg_c_utf8", 'pg_catalog."C"')
        for script in scripts[:-2]:
            await sql(script)
        for path in (next(MIGRATIONS.glob("0549_*.sql")), HERE.parent / "dispatch/pilot_art.sql",
                     HERE / "spending.sql"):
            await sql(path.read_text())
        await sql("""
            insert into private.campus_spend_month(month_start,enabled,ceiling,per_student,approval)
                values(private.spend_month(),true,1000,1000,gen_random_uuid());
            insert into private.campus_spend_lane(month_start,lane,enabled,ceiling,unit_max,max_units,student_units,review)
                select private.spend_month(),lane,true,1000,100,100,10,gen_random_uuid()
                  from unnest(array['profile','pet','origin']) as lane;
            -- Two dispatcher tables normally serialize within category only.
            -- Enter the shared reserve routine from independent sessions to
            -- make contention between categories observable.
            create function private.race(l text) returns boolean language plpgsql as $$
            declare k bytea:=sha256(uuid_send(gen_random_uuid()));
            begin
                perform private.spend_reserve(l,gen_random_uuid(),k,k,1);
                return true;
            exception when sqlstate 'P0550' then return false;
            end $$;
        """)
        calls = [f"select private.race('{lane}') as v"
                 for _ in range(SESSIONS) for lane in ("profile", "pet", "origin")]
        results, _ = await burst(sql, calls)
        check(Counter(results), {True: 10, False: len(calls)-10}, "shared monthly cap")
        check(await sql("select sum(reserved)::int as v from private.campus_spend_ledger"), 1000, "debits")
        # Reconcile known synthetic zeros. Leave exactly one two-call grant.
        await sql("""select private.spend_settle(id,0,gen_random_uuid()) from private.campus_spend_ledger;
                     update private.campus_spend_month set ceiling=200,per_student=200;""")
        await sql(scripts[-2])
        owners = (await sql(scripts[-1]))[:SESSIONS]
        check(await sql(transaction("anon",f"public.written_profile_dispatch('{token}')")), False, "cold tick")
        check(await sql(app(owners[0]).removesuffix("commit;")+"rollback;"), "queued", "aborted reserve")
        replies, _ = await burst(sql, [app(owner) for owner in owners])
        check(Counter(replies), {"queued": 1, "unavailable": SESSIONS-1}, "final reservation")
        winner = owners[replies.index("queued")]
        retries, _ = await burst(sql, [app(winner)]*SESSIONS)
        check(Counter(retries), {"queued": SESSIONS}, "duplicate responses")
        check(await sql("""select json_build_array(count(*),sum(reserved)) as v
                           from private.campus_spend_ledger where actual is null"""), [1,200], "final debit")
        return dict(postgres_major=major, sessions=sessions, competing_lanes=3,
                    attempts=len(calls), reserved=10, admitted_profiles=1,
                    competing_profiles=SESSIONS, idempotent_retries=SESSIONS, provider_calls=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pg-bin", type=Path, help="PostgreSQL 16+ bin directory for private Unix sockets")
    mode.add_argument("--pglite", type=Path, help="PGlite dist/index.js for serial smoke test only")
    print(json.dumps(asyncio.run(run(parser.parse_args())),sort_keys=True))
