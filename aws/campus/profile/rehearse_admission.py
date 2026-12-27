"""Offline 1,000-owner campus burst. No database URL, cloud login, or model calls."""
import argparse
import asyncio
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager
import json
import os
from pathlib import Path
from subprocess import DEVNULL, run
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import UUID, uuid4

import psycopg


OWNERS = 1000
CAPACITY = 119  # 2 hours, 60 seconds/start with the last minute reserved.
SESSIONS = 16
US = "campus-us-sol61"

# Single-session fallback. Preserve a whole BEGIN ... COMMIT in one db.exec.
BRIDGE = """
import {createInterface} from "node:readline";
import {pathToFileURL} from "node:url";
const {PGlite} = await import(pathToFileURL(process.argv[1]).href);
const db = new PGlite();
for await (const line of createInterface({input:process.stdin})) {
  try {
    const results = await db.exec(JSON.parse(line));
    const result = results.findLast(r=>r.rows.length);
    console.log(JSON.stringify({value:result?.rows[0].v ?? null}));
  } catch(e) {
    console.log(JSON.stringify({error:e.message, where:e.where}));
    break;
  }
}
await db.close();
"""


def check(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label} expected {expected}, got {actual}")


@asynccontextmanager
async def local_database(options):
    """Fresh process only. Native mode binds within a private temporary directory."""
    env = {"PATH": os.environ["PATH"], "LC_ALL": "C"}
    pool = asyncio.Queue()
    if options.pglite:
        child = await asyncio.create_subprocess_exec(
            "node", "--input-type=module", "-e", BRIDGE, str(options.pglite.resolve(strict=True)),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=256*1024, env=env)

        async def execute(script):
            child.stdin.write(json.dumps(script).encode() + b"\n")
            await child.stdin.drain()
            answer = json.loads(await child.stdout.readline())
            if "error" in answer:
                raise RuntimeError(answer)
            return answer["value"]

        pool.put_nowait(execute)
        try:
            yield pool
        finally:
            child.stdin.close()
            await child.wait()
        return

    # libpq must never inherit a service file, alternate hostaddr, or pool endpoint.
    if any(key.startswith("PG") for key in os.environ):
        raise RuntimeError("Run native mode with a clean environment (remove PG* variables)")
    pg = options.pg_bin.resolve(strict=True)
    with TemporaryDirectory(prefix="written-pg-", dir="/tmp") as folder:
        data = Path(folder) / "data"
        ctl = [pg / "pg_ctl", "-D", data, "-w", "-s"]
        run([pg / "initdb", "-D", data, "-U", "postgres", "--no-locale", "-E", "UTF8",
             "--auth-host=reject", "--auth-local=trust"], check=True, stdout=DEVNULL, env=env)
        run([*ctl, "-l", Path(folder) / "postgres.log", "-o",
             f"-h '' -k {folder} -c jit=off -c statement_timeout=60000", "start"], check=True, env=env)
        try:
            async with AsyncExitStack() as stack:
                pids = set()
                for _ in range(SESSIONS):
                    db = await stack.enter_async_context(await psycopg.AsyncConnection.connect(
                        host=folder, port=5432, dbname="postgres", user="postgres", connect_timeout=10,
                        autocommit=True, prepare_threshold=None))
                    pids.add((await (await db.execute("select pg_backend_pid()")).fetchone())[0])

                    async def execute(script, session=db):
                        result = await session.execute(script)
                        value = None
                        while True:
                            if result.description and result.description[0].name == "v":
                                value, = await result.fetchone()
                            if not result.nextset():
                                return value

                    pool.put_nowait(execute)
                check(len(pids), SESSIONS, "independent PostgreSQL backends")
                yield pool
        finally:
            run([*ctl, "-m", "fast", "stop"], check=True, env=env)


def transaction(role, query, owner=None):
    claim = f"set local request.jwt.claim.sub='{UUID(owner)}';" if owner else ""
    return f"begin; set local role {role}; {claim} select {query} as v; commit;"


def app(account, action="request", *, target=None):
    # Values are generated in this fixture, never copied from an external service.
    owner, batch = account
    key = f"'{UUID(target or batch)}'"
    rpc = {"request": f"api.request_campus_profile({key},null,array['chatgpt'],'campus-profile-us-v1')",
           "status": f"api.campus_profile_status({key})",
           "revoke": f"api.revoke_campus_profile({key})"}[action]
    return transaction("authenticated", f"(select state from {rpc})", owner)


def fixture():
    import test_fixture
    from test_profile_contract import CATALOGUE, HERE
    token = uuid4().hex + uuid4().hex
    donor = str(uuid4())
    cohort = f"""
        begin;
        delete from private.personality_jobs where user_id='{donor}';
        create temporary table cohort on commit drop as
            select i,gen_random_uuid() as uid,gen_random_uuid() as batch
              from generate_series(1,{OWNERS}) i;
        insert into auth.users(id,email) select uid,uid::text||'@example.invalid' from cohort;
        insert into public.source_connections(user_id,source,record_count,last_distilled_at)
            select uid,'chatgpt',1,now() from cohort;
        insert into storage.objects(bucket_id,name,owner_id,version,metadata)
            select 'library-photos',private.import_storage_root(uid)||'/internal-import.json',
                   uid::text,'1',jsonb_build_object('size',128) from cohort;
        insert into public.distilled_records
            (user_id,source,data_type,item_id,name,creator,detail,extra,collected_at)
            select uid,d.source,d.data_type,d.item_id,d.name,d.creator,d.detail,
                   jsonb_set(d.extra,'{{import_id}}',to_jsonb(batch)),now()
              from cohort cross join public.distilled_records d
             where d.user_id='{donor}' and d.source='chatgpt';
        create index fixture_lookup on public.distilled_records(user_id,source,data_type,item_id);
        insert into private.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources)
            select uid,now()+interval '3 hours',1,array['chatgpt'] from cohort;
        insert into private.campus_profile_budget(closes_at,jobs_left,calls_left,max_photos,max_bytes)
            values(now()+interval '3 hours',{OWNERS},{OWNERS*2},10,50000);
        insert into private.campus_profile_dispatch(token_sha,pipeline,enabled_until,remaining)
            values(sha256(convert_to('{token}','UTF8')),'{US}',now()+interval '3 hours',{OWNERS});
        select json_agg(json_build_array(uid,batch) order by i) as v from cohort;
        commit;"""
    return token, [test_fixture.bootstrap_sql(), (HERE/"profile.sql").read_text(),
                   (HERE/"archive.sql").read_text(), CATALOGUE, (HERE/"catalogue.sql").read_text(),
                   (HERE/"dispatch.sql").read_text(), (HERE/"admission.sql").read_text(),
                   test_fixture.seed_sql(donor, str(uuid4())), cohort]


async def burst(sql, queries):
    # No task may enter the pool before all callers are waiting.
    gate = asyncio.Barrier(len(queries)+1)

    async def send(query):
        await gate.wait()
        return await sql(query), perf_counter()

    tasks = [asyncio.create_task(send(q)) for q in queries]
    await gate.wait()
    results = await asyncio.gather(*tasks)
    values, ends = zip(*results)
    return values, sorted(ends)


async def ledger(sql, granted, queued):
    check(await sql("""select json_build_array(jobs_left,calls_left,
            (select count(*) from private.campus_profile_consent),
            (select coalesce(sum(reserved_calls),0) from private.campus_profile_consent),
            (select count(*) from private.personality_jobs),
            (select count(*) from private.campus_profile_runs where state='queued'),
            (select count(*) from private.campus_profile_routes where jobs_left=0))
            as v from private.campus_profile_budget"""),
          [OWNERS-granted, 2*(OWNERS-granted), granted, granted*2, granted, queued, granted], "ledger")


async def run_load(pool, material):
    async def sql(script):
        execute = await pool.get()
        try:
            return await execute(script)
        finally:
            pool.put_nowait(execute)

    token, scripts = material
    major = await sql("select current_setting('server_version_num')::integer/10000 as v")
    if major == 16:
        # The unrelated 0547 city-name validator uses a PG17-only collation.
        # This fixture contains no cities. Do not apply this to the profile,
        # queue, grant, or dispatch scripts, or use it for artwork validation.
        check(scripts[0].count("pg_catalog.pg_c_utf8"), 2, "0547 collation references")
        scripts[0] = scripts[0].replace("pg_catalog.pg_c_utf8", 'pg_catalog."C"')
    for script in scripts[:-1]:
        await sql(script)
    accounts = await sql(scripts[-1])
    check(len(accounts), OWNERS, "cohort")
    dispatch = transaction("anon", f"public.written_profile_dispatch('{token}')")
    check(await sql(dispatch), False, "cold start")
    # A database connection drops before commit, after the RPC returned queued.
    check(await sql(app(accounts[0]).removesuffix("commit;") + "rollback;"), "queued", "interrupted request")
    await ledger(sql, 0, 0)
    start = perf_counter()
    replies, times = await burst(sql, [app(account) for account in accounts])
    check(Counter(replies), {"queued": CAPACITY, "unavailable": OWNERS-CAPACITY}, "burst")
    admitted = [a for a, reply in zip(accounts, replies) if reply == "queued"]
    waiting = [a for a, reply in zip(accounts, replies) if reply == "unavailable"]
    await ledger(sql, CAPACITY, CAPACITY)
    # Simulate a lost HTTP response and concurrent taps by an already admitted owner.
    duplicates, _ = await burst(sql, [app(a) for a in admitted] + [app(admitted[0])]*16)
    check(Counter(duplicates), {"queued": len(duplicates)}, "idempotent retry")
    for action, expected in (("status", "absent"), ("revoke", "denied"), ("request", "denied")):
        foreign, _ = await burst(sql, [app(other, action, target=a[1]) for a, other in zip(admitted, waiting)])
        check(Counter(foreign), {expected: CAPACITY}, "cross-account " + action)
    await ledger(sql, CAPACITY, CAPACITY)
    waves = 1
    while waiting:
        withdrawals, _ = await burst(sql, [app(a, "revoke") for a in admitted])
        check(Counter(withdrawals), {"revoked": len(admitted)}, "drain")
        check(await sql(app(admitted[0])), "revoked", "delayed retry after withdrawal")
        admitted, waiting = waiting[:CAPACITY], waiting[CAPACITY:]
        resumes, _ = await burst(sql, [app(a) for a in admitted])
        check(Counter(resumes), {"queued": len(admitted)}, "retry after backpressure")
        await ledger(sql, OWNERS-len(waiting), len(admitted))
        waves += 1
    recovery = await recover(sql, admitted, dispatch)
    await ledger(sql, OWNERS, 0)
    return dict(server=await sql("select current_setting('server_version') as v"),
                sessions=pool.qsize(), users=OWNERS, first_burst=Counter(replies),
                burst_elapsed_ms={str(p): round(1000*(times[p*OWNERS//100-1]-start))
                                  for p in (50,95,99,100)},
                duplicate_requests=len(duplicates), cross_account_checks=3*CAPACITY, waves=waves,
                unique_grants=OWNERS, reserved_calls=2*OWNERS, live_calls=0, recovery=recovery)


async def recover(sql, admitted, dispatch):
    withdrawn, _ = await burst(sql, [app(a, "revoke") for a in admitted[3:]])
    check(Counter(withdrawn), {"revoked": len(admitted)-3}, "final drain")
    signals, _ = await burst(sql, [dispatch]*8)
    check(Counter(signals), {True: 1, False: 7}, "duplicate launch")
    take = transaction("written_profile_worker",
                       f"private.campus_profile_take('{US}') - 'data'")
    claims, _ = await burst(sql, [take]*8)
    tickets = [str(UUID(c["ticket"])) for c in claims if c]
    check((len(tickets), len(set(tickets))), (3, 3), "distinct leases")
    pre, post, withdrawn = tickets

    async def guard(ticket, action):
        return await sql(transaction("written_profile_worker",
                                    f"private.campus_profile_guard('{ticket}','{action}')"))

    async def account(ticket):
        return await sql(f"""select json_build_array(user_id,import_id) as v
                              from private.campus_profile_runs where ticket='{ticket}'""")

    pre_user, post_user, withdrawing = [await account(t) for t in tickets]
    check(await sql(app(withdrawing, "revoke")), "revoked", "active withdrawal")
    check(await guard(withdrawn, "send"), False, "withdrawn send")
    check(await guard(post, "send"), True, "record simulated submission")
    # A worker disappears before submission. Another loses its provider response.
    await sql("""update private.campus_profile_runs set expires=now() where state='running';
                 update private.campus_profile_dispatch set last_signal=now()-interval '46 seconds';""")
    check(await sql(dispatch), True, "replacement signal")
    check(await sql(app(pre_user, "status")), "queued", "recoverable")
    check(await sql(app(post_user)), "held", "uncertain provider response")
    for ticket in tickets:
        for action in ("refresh", "send"):
            check(await guard(ticket, action), False, "stale ticket")
    for expected in ("queued", "held"):
        retry = str(UUID((await sql(take))["ticket"]))
        check(await account(retry), pre_user, "retry owner")
        check(retry in tickets, False, "new ticket")
        tickets.append(retry)
        check(await guard(retry, "hold"), True, "pre-send failure")
        check(await sql(app(pre_user)), expected, "bounded retries")
    check(await sql(take), None, "no replay")
    check(await sql("""select json_build_array(sum(attempts),max(attempts),sum(submitted),
                 count(*) filter(where revoked_at is not null)) as v from private.campus_profile_consent"""),
          [5, 3, 1, OWNERS-2], "recovery accounting")
    check(await sql("""select count(*) as v from private.campus_profile_runs
                      where state<>'held' or ticket is not null or receipt is not null"""), 0, "cleanup")
    return dict(contending_claims=8, unique_leases=3, expired_before_send="requeued",
                max_attempts=3, expired_after_send="held", withdrawn=OWNERS-2, live_tickets=0)


async def main(material=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pg-bin", type=Path, help="local PostgreSQL bin directory")
    mode.add_argument("--pglite", type=Path, help="local PGlite dist/index.js (serialized SQL)")
    options = parser.parse_args()
    async with local_database(options) as pool:
        result = await run_load(pool, material or fixture())
    print(json.dumps(dict(engine="pglite" if options.pglite else "postgres", **result), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
