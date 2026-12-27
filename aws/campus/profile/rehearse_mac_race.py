"""Race Mac publication against a route change in a fresh local PostgreSQL cluster."""
import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

from psycopg.errors import LockNotAvailable

from rehearse_admission import check, fixture, local_database
from test_fixture import seed_sql
from test_mac_supervisor import fleet, worker


async def reserve(session, owner):
    """Run the worker's synchronous guard on the same backend as the write."""
    loop = asyncio.get_running_loop()

    def execute(query, params=()):
        if params:
            check(params, (owner,), "owner binding")
            query = query.replace("%s", f"'{owner}'")
        # The local-only harness transports one JSON value per statement.
        rows = session(f"select row_to_json(r) as v from ({query}) r")
        result = asyncio.run_coroutine_threadsafe(rows, loop).result(timeout=10)
        return SimpleNamespace(fetchone=lambda: tuple(result.values()))

    try:
        await asyncio.to_thread(worker.require_mac_owner, SimpleNamespace(execute=execute), owner)
    except worker.MacRouteBlocked as exc:
        return str(exc)
    return "allowed"


async def run(options):
    async with local_database(options) as pool:
        mac = pool.get_nowait()
        operator = mac if options.pglite else pool.get_nowait()
        _, scripts = fixture()
        major = await mac("select current_setting('server_version_num')::integer/10000 as v")
        if major == 16:
            # Same unrelated city collation adaptation as rehearse_admission.
            check(scripts[0].count("pg_catalog.pg_c_utf8"), 2, "0547 collation references")
            scripts[0] = scripts[0].replace("pg_catalog.pg_c_utf8", 'pg_catalog."C"')
        for script in scripts[:-1]:  # One pending legacy import, no campus queue or budget.
            await mac(script)
        owner = UUID(await mac("select user_id::text as v from private.personality_jobs"))
        other = uuid4()
        await mac(seed_sql(other, uuid4()))
        await mac("update private.personality_jobs set ready_at=now()")
        roster = f"select json_agg(user_id::text order by user_id) as v from ({fleet.DISCOVER_UNROUTED}) q"
        both = sorted([str(owner), str(other)])
        insert = f"""insert into private.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources)
                     values ('{owner}',now()+interval '1 hour',1,array['chatgpt'])"""
        begin = "begin isolation level read committed"
        blocked = "Profile reserved for campus processing"

        # Mac first. Keep the actual publication guard's shared lock while
        # attempting a competing grant, then roll back the synthetic write.
        await mac(begin)
        check(await mac(roster), both, "initial discovery")
        check(await reserve(mac, owner), "allowed", "eligible publisher")
        if not options.pglite:
            try:
                await operator(insert)
            except LockNotAvailable as exc:
                check(exc.diag.message_primary, "profile-route-busy", "route fence")
            else:
                raise AssertionError("route changed during Mac publication")
        check(await mac(f"""update private.personality_jobs set completed_at=clock_timestamp()
                            where user_id='{owner}' and completed_at is null
                            returning completed_at is not null as v"""), True, "publication control")
        await mac("rollback")

        # Route first. A worker starting with a still-valid discovery result
        # must lose the race even before the route row becomes visible.
        if options.pglite:
            await operator(insert)
            await mac(begin)
        else:
            await mac(begin)
            await operator("begin")
            await operator(insert)
            check(await mac(roster), both, "grant not committed")
            check(await reserve(mac, owner), "Profile route change in progress", "overlapping writer")
            check(await reserve(mac, other), "allowed", "independent owner")
            await operator("commit")
        check(await reserve(mac, owner), blocked, "delayed writer after commit")
        await mac("rollback")

        for state in ("paused=true", "paused=false,jobs_left=0",
                      "jobs_left=1,expires_at=now()-interval '1 hour'"):
            await operator("update private.campus_profile_routes set " + state)
            await mac(begin)
            check(await mac(roster), [str(other)], "no desktop fallback")
            check(await reserve(mac, owner), blocked, "publication denied")
            check(await reserve(mac, other), "allowed", "unaffected legacy owner")
            await mac("rollback")
        check(await mac("select count(*)::int as v from private.personality_jobs where completed_at is null"),
              2, "no committed results")
        return dict(postgres_major=major, overlapping_transactions=not options.pglite,
                    race_orders=0 if options.pglite else 2, delayed_writer_blocked=True,
                    fallback_states_denied=3, provider_calls=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pg-bin", type=Path, help="PostgreSQL 16+ bin directory, private Unix sockets only")
    mode.add_argument("--pglite", type=Path, help="PGlite dist/index.js for serial smoke only")
    print(json.dumps(asyncio.run(run(parser.parse_args())), sort_keys=True))
