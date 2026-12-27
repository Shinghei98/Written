"""Race launch and claim limits using private PostgreSQL or serial PGlite. No AWS or model calls."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from uuid import UUID, uuid4

from cohort import with_spending
from rehearse_admission import SESSIONS, app, burst, check, fixture, local_database, transaction


PROFILE = Path(__file__).resolve().parents[1] / "profile"


async def run(options):
    async with local_database(options) as pool:
        async def sql(script):
            execute = await pool.get()
            try:
                return await execute(script)
            finally:
                pool.put_nowait(execute)

        sessions = pool.qsize()
        check(sessions, 1 if options.pglite else SESSIONS, "database connections")
        major = await sql("select current_setting('server_version_num')::integer/10000 as v")
        token, scripts = fixture()
        if major == 16:
            # Same unused 0547 city collation adaptation as the admission rehearsal.
            check(scripts[0].count("pg_catalog.pg_c_utf8"), 2, "0547 collation references")
            scripts[0] = scripts[0].replace("pg_catalog.pg_c_utf8", 'pg_catalog."C"')
        scripts = with_spending(scripts, SESSIONS, closed_overlays=(
            PROFILE / "warm_pool.sql", PROFILE / "warm_dispatch.sql"))
        for script in scripts[:-1]:
            await sql(script)
        accounts = (await sql(scripts[-1]))[:SESSIONS]
        event = uuid4()
        insert_event = f"""insert into private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,
                        max_active,launches_left,paused,starts_per_minute)
                  values('{event}',now()-interval '10 minutes',now()-interval '1 minute',
                         now()+interval '1 hour',2,2,false,1)"""
        if sessions > 1:
            # Keep a real transaction open on a different connection. No
            # sleeps or test-only updates simulate mutual exclusion here.
            held = await pool.get()
            try:
                await held("begin; set local role written_profile_worker; "
                           "select private.campus_profile_take('campus-us-sol61')")
                await sql(f"""do $$ begin
                    {insert_event};
                    raise exception 'event raced an ordinary claim';
                    exception when lock_not_available then
                        if sqlerrm <> 'Profile mode busy' then raise; end if;
                    end $$""")
                await held("rollback")
                await held("begin; " + insert_event)
                await sql(f"""begin; set local lock_timeout='2s'; set local role anon;
                    do $$ begin
                    perform public.written_profile_heartbeat('{token}');
                    raise exception 'ordinary heartbeat raced a mode change';
                    exception when insufficient_privilege then
                        if sqlerrm <> 'Dispatch denied' then raise; end if;
                    end $$; commit""")
            finally:
                await held("rollback")
                pool.put_nowait(held)
        await sql(insert_event)

        def launch(active):
            return transaction("anon", f"public.written_profile_pool_dispatch('{token}','{event}',{active},2)")

        take = transaction("written_profile_worker", f"private.campus_profile_pool_take('{event}')->>'ticket'")
        launches, _ = await burst(sql, [launch(0)] * SESSIONS)
        check(Counter(launches), {2: 1, 0: SESSIONS-1}, "one prewarm batch")
        check(await sql(app(accounts[0])), "unavailable", "launch is not a ready worker")
        check(await sql(take), None, "first poll sees no jobs")
        admissions, _ = await burst(sql, [app(account) for account in accounts])
        check(Counter(admissions), {"queued": SESSIONS}, "authorized profiles")

        async def compete(expected):
            replies, _ = await burst(sql, [take] * SESSIONS)
            tickets = [UUID(value) for value in replies if value is not None]
            check(len(tickets), expected, "one claim per allowed start")
            return tickets[0] if tickets else None

        # Advance the next-start clock between waves. Never alter any ticket,
        # reservation, account, or consent while competing for a job.
        advance = "update private.campus_profile_pool set next_start=now()"
        first = await compete(1)
        await sql(advance)
        second = await compete(1)
        check(first != second, True, "distinct worker tickets")
        await sql(advance)
        await compete(0)  # Both slots occupied even though pacing allows another start.

        def submit(ticket):
            return transaction("written_profile_worker", f"private.campus_profile_guard('{ticket}','send')")

        # Expire one before a simulated submission and one just after. Even a
        # saturated scheduler must recover the first and hold the second.
        check(await sql(submit(second)), True, "one simulated send")
        await sql("update private.campus_profile_runs set expires=now()-interval '1 second' where state='running'")
        check(await sql(launch(2)), 0, "no startup while saturated")
        check(await sql("""select json_build_array(count(*) filter(where state='queued' and calls=0),
                        count(*) filter(where state='held' and calls=1),count(ticket)) as v
                          from private.campus_profile_runs"""), [SESSIONS-1, 1, 0], "recovered only unsent lease")
        for ticket in (first, second):
            check(await sql(submit(ticket)), False, "expired ticket rejected")

        # Allow every contender enough space, but leave only one job credit.
        await sql("update private.campus_profile_dispatch set remaining=1")
        check(await compete(1) not in (first, second), True, "new lease after recovery")
        await sql(advance)
        await compete(0)
        check(await sql("""select json_build_array(remaining,launches_left,
                  (select sum(attempts) from private.campus_profile_consent),
                  (select sum(submitted) from private.campus_profile_consent),
                  (select count(*) from private.campus_spend_ledger),
                  (select sum(units) from private.campus_spend_ledger)) as v
              from private.campus_profile_dispatch join private.campus_profile_pool using(singleton)"""),
              [0, 0, 3, 1, SESSIONS, 2*SESSIONS], "separate launch, job and spending limits")
        return dict(postgres_major=major, sessions=sessions, contenders=SESSIONS,
                    overlapping_mode_checks=2 if sessions > 1 else 0,
                    launch_batches=1, slots=2, claims=3, held_submissions=1, expired_tickets_denied=2,
                    reservations=SESSIONS, provider_calls=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pg-bin", type=Path, help="PostgreSQL 16+ bin directory, private sockets only")
    mode.add_argument("--pglite", type=Path, help="PGlite dist/index.js for the serial smoke test")
    print(json.dumps(asyncio.run(run(parser.parse_args())), sort_keys=True))
