"""7e. Offline PostgreSQL admissions and status bursts plus separate queue projections."""
import argparse
import asyncio
from collections import Counter
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from random import Random
from time import perf_counter
from uuid import UUID

import rehearse_admission as admission
from rehearse_admission import app, check, transaction

# Proposal in docs/CAMPUS-AWS.md. A mock queue can falsify a target, never certify it.
RPC_MS, WAIT_SECONDS, PROFILE_SECONDS = 500, 120, 900
CLIENTS, PHOTOS, BYTES = 100, 25, 1_000_000
# Only these synthetic metadata rows and their indexes are sized. No photo bytes.
SIZE = """select sum(pg_total_relation_size(rel))::bigint as v from unnest(array[
    'storage.objects','public.source_connections','private.campus_profile_consent',
    'private.personality_jobs','private.campus_profile_runs','private.personality_photo_inputs',
    'private.personality_photo_items']::regclass[]) s(rel)"""


def percentile(values, p):
    return sorted(values)[ceil(len(values)*p/100)-1]


def project(count, spacing, tick, busy):
    """One worker. A new submission just misses a coincident scheduler tick."""
    waits, starts, ready = [], [], tick
    for i in range(count):
        arrival = i*spacing
        start = max(ready, (arrival//tick+1)*tick)
        starts.append(start)
        waits.append(start-arrival)
        ready = start + ceil(busy/tick)*tick
    p95 = percentile(waits, 95)
    return dict(wait_p95_s=p95, finish_p95_s=p95+busy, last_finish_s=starts[-1]+busy,
                backlog_30m=sum(i*spacing < 1800 < t for i, t in enumerate(starts)),
                past_expiry=sum(w+busy >= 7200 for w in waits),
                fits_targets=p95 <= WAIT_SECONDS and p95+busy <= PROFILE_SECONDS)


def projections(tick):
    # The current rule can issue at most one signal a minute. Queue figures
    # assume no launch errors. Work beyond the deadline would fail in practice.
    cases = {"25_in_30m": (25, 72), "25_every_2m": (25, 120),
             "50_in_30m": (50, 36), "100_in_30m": (100, 18), "50_at_once": (50, 0)}
    output = {}
    for busy in (45, 90, 150):
        output[str(busy)] = dict(spacing_s=ceil(busy/tick)*tick,
                                 scenarios={case: project(n, gap, tick, busy)
                                            for case, (n, gap) in cases.items()})
    check(output["45"]["scenarios"]["50_in_30m"]["fits_targets"],
          False, "current tick cannot sustain 50 ready imports in 30 minutes")
    check(output["90"]["scenarios"]["25_every_2m"]["wait_p95_s"], 60, "paced baseline")
    return output


def with_spending(scripts, count, *, closed_overlays=()):
    """Install the closed overlay before seeding this disposable fixture.

    Use exactly three synthetic units per student. No art or real prices.
    A duplicate debit would either exhaust the pool or fail the ledger check.
    """
    from test_fixture import MIGRATIONS
    campus = Path(__file__).resolve().parents[1]
    overlay = [path.read_text() for path in (
        next(MIGRATIONS.glob("0549_*.sql")), campus/"dispatch/pilot_art.sql",
        campus/"budget/spending.sql", *closed_overlays)]
    overlay.append(f"""
        insert into private.campus_spend_month(month_start,enabled,ceiling,per_student,approval)
            values(private.spend_month(),true,{3*count},3,gen_random_uuid());
        insert into private.campus_spend_lane
            (month_start,lane,enabled,ceiling,unit_max,max_units,student_units,review)
            values(private.spend_month(),'profile',true,{3*count},1,{3*count},3,gen_random_uuid());
    """)
    return scripts[:-2] + overlay + scripts[-2:]


async def clients(pool, material, *, spending=False):
    async def sql(script):
        execute = await pool.get()
        try:
            return await execute(script)
        finally:
            pool.put_nowait(execute)

    token, original = material
    scripts = list(original)
    if spending:
        scripts = with_spending(scripts, CLIENTS)
    if await sql("select current_setting('server_version_num')::integer/10000 as v") == 16:
        # Same isolated 0547 city collation adaptation as rehearse_admission.
        check(scripts[0].count("pg_catalog.pg_c_utf8"), 2, "0547 collation references")
        scripts[0] = scripts[0].replace("pg_catalog.pg_c_utf8", 'pg_catalog."C"')
    for script in scripts[:-1]:
        await sql(script)
    cohort = (await sql(scripts[-1]))[:CLIENTS]
    check(len(cohort), CLIENTS, "synthetic users")
    tick = await sql("select seconds_per_start as v from private.campus_profile_budget")
    check(tick, 60, "fixture cadence differs from one-minute scheduler")
    before = await sql(SIZE)
    photos = [dict(file=f"{i:032x}.jpg", kind="captured", created="2025-01-12",
                   sha256=sha256(str(i).encode()).hexdigest()) for i in range(1, PHOTOS+1)]
    manifest = json.dumps(dict(selection="visible-library-v1", visibility="visible-only-v1",
                               count=PHOTOS, photos_still_to_upload=0, photos=photos))
    owners = ",".join(f"'{UUID(account[0])}'" for account in cohort)
    # Set the fixture-only allowance to the proposed student selection cap.
    await sql(f"""
        update private.campus_profile_routes set allowed_sources=array['chatgpt','photos']
            where user_id in ({owners});
        update private.campus_profile_budget set max_photos={PHOTOS},max_bytes={PHOTOS*BYTES};
        insert into public.source_connections(user_id,source,record_count,last_distilled_at)
            select user_id,'photos',{PHOTOS},now() from private.campus_profile_routes
            where user_id in ({owners});
        insert into storage.objects(bucket_id,name,owner_id,version,metadata)
            select 'library-photos',private.import_storage_root(user_id)||'/'||(p->>'file'),
                   user_id::text,'1',jsonb_build_object('size',{BYTES})
              from private.campus_profile_routes cross join jsonb_array_elements('{manifest}'::jsonb->'photos') p
             where user_id in ({owners});
        analyze;""")
    dispatch = transaction("anon", f"public.written_profile_dispatch('{token}')")
    check(await sql(dispatch), False, "idle before first admission")

    def request(account):
        return transaction("authenticated", f"""(select state from api.request_campus_profile(
            '{UUID(account[1])}','{manifest}'::jsonb,array['chatgpt','photos'],'campus-profile-us-v1'))""",
                           account[0])

    timings = {}

    async def measure(label, queries, expected, *, jitter=False):
        ready = asyncio.Barrier(len(queries))
        random = Random(7)

        async def one(query):
            delay = random.random() if jitter else 0
            await ready.wait()
            if delay:
                # One second of random spread added to the common poll delay.
                await asyncio.sleep(delay)
            start = perf_counter()
            execute = await pool.get()
            acquired = perf_counter()
            try:
                response = await execute(query)
            finally:
                pool.put_nowait(execute)
            end = perf_counter()
            return response, (end-start)*1000, (acquired-start)*1000, (end-acquired)*1000

        results = await asyncio.gather(*(one(q) for q in queries))
        replies, elapsed, waiting, executing = zip(*results)
        check(Counter(replies), {expected: len(queries)}, label)
        timings[label] = dict(n=len(queries), **{f"p{p}_ms": round(percentile(elapsed, p), 1)
                                                for p in (50, 95, 99)},
                              p95_ok=percentile(elapsed, 95) <= RPC_MS)
        if label.startswith("admission_"):
            # Diagnostic percentiles are independent. The target always uses
            # each caller's whole time, including waiting for a connection.
            timings[label].update(pool_wait_ms_p95=round(percentile(waiting, 95), 1),
                                  connection_ms_p95=round(percentile(executing, 95), 1))

    for wave in (0, 1):
        await measure(f"admission_{wave+1}", [request(a) for a in cohort[wave*50:wave*50+50]], "queued")
    after = await sql(SIZE)
    status = [app(a, "status") for a in cohort]
    await measure("status", status, "queued")
    await measure("status_jitter", status, "queued", jitter=True)
    await measure("reconnect_request", [request(a) for a in cohort], "queued")
    await measure("reconnect_status", status, "queued")
    await measure("other_owner", [app(a, "status", target=b[1])
                                  for a, b in zip(cohort, cohort[1:]+cohort[:1])], "absent")
    # Reconnect cannot debit the same owner again or take another snapshot.
    ledger = await sql("""select json_build_array(jobs_left, calls_left,
        (select count(*) from private.campus_profile_consent),
        (select sum(reserved_calls) from private.campus_profile_consent),
        (select sum(submitted) from private.campus_profile_consent),
        (select count(*) from private.personality_photo_items),
        (select count(*) from private.campus_profile_runs where state='queued'))
        as v from private.campus_profile_budget""")
    check(ledger, [admission.OWNERS-100, 2*admission.OWNERS-300, 100, 300, 0, 2500, 100], "one grant each")
    await measure("withdraw", [app(a, "revoke") for a in cohort], "revoked")
    check(await sql(dispatch), False, "withdrawal drain")
    check(await sql("select count(*) as v from private.campus_profile_runs where state<>'held'"), 0, "idle")
    if spending:
        # Withdrawal alone cannot establish a final provider charge. Preserve
        # the original holds until reconciliation, even on the last balance.
        holds = await sql("""select json_build_array(count(*),count(distinct student),
            sum(units),sum(reserved),count(actual)) as v from private.campus_spend_ledger""")
        check(holds, [CLIENTS, CLIENTS, 3*CLIENTS, 3*CLIENTS, 0], "unique unsettled reservations")
    return dict(sessions=pool.qsize(), seconds_per_start=tick, clients=CLIENTS, timings=timings,
                grants=ledger[2], call_reservations=ledger[3], submissions=ledger[4], photo_rows=ledger[5],
                photo_bytes_per_owner_modeled=PHOTOS*BYTES, selected_table_bytes_before=before,
                selected_table_bytes_after=after, growth_bytes=after-before,
                projected_growth_1000_plus_30pct_bytes=ceil((after-before)*13))


async def main(material=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pglite", type=Path, help="PGlite dist/index.js, one serialized connection")
    mode.add_argument("--pg-bin", type=Path, help="local PostgreSQL bin, private socket only")
    parser.add_argument("--compare-spending", action="store_true",
                        help="repeat the 100-owner workload in a fresh database with spending controls")
    parser.add_argument("--repeat-pairs", action="store_true",
                        help="measure three independent pairs, alternating which configuration goes first")
    options = parser.parse_args()
    if options.repeat_pairs and not options.compare_spending:
        parser.error("--repeat-pairs requires --compare-spending")
    fixture = material or admission.fixture()
    async with admission.local_database(options) as pool:
        cohort = await clients(pool, fixture)
    # Separate database. A withdrawal, rather than completed work, frees each
    # slot in this text-only overload test. Do not infer production throughput.
    async with admission.local_database(options) as pool:
        burst = await admission.run_load(pool, fixture)
    result = dict(engine="pglite" if options.pglite else "postgres", synthetic=True,
                  live_calls=0, sql_100=cohort, text_burst_1000=burst,
                  proposed_targets=dict(rpc_ms=RPC_MS, wait_s=WAIT_SECONDS, finish_s=PROFILE_SECONDS),
                  modeled_one_worker_by_busy_seconds=projections(cohort["seconds_per_start"]))
    if options.compare_spending:
        async with admission.local_database(options) as pool:
            result["sql_100_with_spending"] = await clients(pool, fixture, spending=True)
    if options.repeat_pairs:
        # No rerunning until green. Always report all three samples, including
        # misses in the original trial. Never reuse a warmed data directory.
        samples = {"baseline": [cohort], "spending": [result["sql_100_with_spending"]]}
        for mode in ("spending", "baseline", "baseline", "spending"):
            async with admission.local_database(options) as pool:
                samples[mode].append(await clients(pool, fixture, spending=mode == "spending"))
        summary = {}
        for mode, runs in samples.items():
            waves = [[r["timings"][label] for label in ("admission_1", "admission_2")] for r in runs]
            summary[mode] = dict(
                waves_ms=[[w["p95_ms"] for w in pair] for pair in waves],
                pool_wait_ms=[[w["pool_wait_ms_p95"] for w in pair] for pair in waves],
                connection_ms=[[w["connection_ms_p95"] for w in pair] for pair in waves],
                waves_missing_target=sum(not w["p95_ok"] for pair in waves for w in pair))
        result["repeated_admission_p95"] = summary
    # Keep the portable runner's aggregate result below its environment limit.
    print(json.dumps(result, separators=(",", ":")) if material else json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
