"""Synthetic campus processing through signed review. No external DB, files, models or AWS."""
import argparse
import asyncio
from collections import Counter
from contextlib import redirect_stdout
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import UUID

from psycopg.sql import Literal
import rehearse_admission as admission
from rehearse_admission import app, burst, check, transaction
from replay import client
from bedrock_provider import BedrockProvider
import profile_replay
import profile_store
import profile_worker

WORKERS = 4
MARKER, PHOTO = client.FILES
IMAGE = client.photo()
MANIFEST = json.dumps(dict(selection="visible-library-v1", visibility="visible-only-v1",
                          count=1, photos_still_to_upload=0,
                          photos=[dict(file=PHOTO, kind="captured", created="2025-01-12",
                                       sha256=sha256(IMAGE).hexdigest())]))


def request(account):
    owner, batch = account
    return transaction("authenticated", f"""(select state from api.request_campus_profile(
        '{UUID(batch)}','{MANIFEST}'::jsonb,array['chatgpt','photos'],'campus-profile-us-v1'))""", owner)


def review(account, other):
    owner, batch = account
    return transaction("authenticated", f"""jsonb_build_array(
        (select state from api.campus_profile_status('{UUID(batch)}')),
        (select (payload->>'ready')::boolean and payload->>'items' like '%playing chess%'
            from api.personality_claim_review('{UUID(batch)}')),
        not exists(select from api.personality_claim_review('{UUID(other[1])}')
            where (payload->>'ready')::boolean or jsonb_array_length(payload->'items')>0))""", owner)


async def setup(sql, total):
    check(profile_worker.PIPELINE, admission.US, "use the US test environment")
    token, scripts = admission.fixture()
    major = await sql("select current_setting('server_version_num')::integer/10000 as v")
    if major == 16:
        # Same city-only compatibility fixture as rehearse_admission.
        check(scripts[0].count("pg_catalog.pg_c_utf8"), 2, "0547 collation references")
        scripts[0] = scripts[0].replace("pg_catalog.pg_c_utf8", 'pg_catalog."C"')
    for script in scripts[:-1]:
        await sql(script)
    accounts = await sql(scripts[-1])
    check(len(accounts), admission.OWNERS, "cohort")
    # Use the same immutable synthetic checkerboard for each account. Object paths,
    # marker bytes, grants, import IDs and published receipts belong to each owner.
    await sql(f"""
        update storage.objects set metadata=jsonb_build_object('size',{len(client.marker(accounts[0][0]))})
          where name like '%/internal-import.json';
        insert into public.source_connections(user_id,source,record_count,last_distilled_at)
            select user_id,'photos',1,now() from private.campus_profile_routes;
        insert into storage.objects(bucket_id,name,owner_id,version,metadata)
            select 'library-photos',private.import_storage_root(user_id)||'/{PHOTO}',user_id::text,
                   '1',jsonb_build_object('size',{len(IMAGE)}) from private.campus_profile_routes;
        update private.campus_profile_routes set allowed_sources=array['chatgpt','photos'],
            expires_at=now()+interval '24 hours' where not paused;
        update private.campus_profile_budget set jobs_left={total},calls_left={3*total},
            closes_at=now()+interval '24 hours' where singleton;
        update private.campus_profile_dispatch set remaining={total},enabled_until=now()+interval '24 hours'
            where singleton;
        analyze;""")
    dispatch = transaction("anon", f"public.written_profile_dispatch('{token}')")
    check(await sql(dispatch), False, "cold start")
    return accounts[:total], dispatch


class WorkerDatabase:
    """Run the unchanged Store's scalar queries in ticket-only transactions."""

    def __init__(self, sync):
        self.sync = sync

    def execute(self, stmt, args):
        fields = stmt.removeprefix("select ").split("%s")
        check(len(fields), len(args)+1, "worker argument count")
        # Literal adapts UUIDs and report JSON. Never accept SQL from a worker reply.
        call = fields[0] + "".join(Literal(a).as_string() + field for a,field in zip(args, fields[1:]))
        value = self.sync(transaction("written_profile_worker", call))
        return self.Result(value)

    class Result:
        def __init__(self, value):
            self.value = value

        def fetchall(self):
            return [(self.value,)]


class SampleArchive:
    def __init__(self, sync, owner, ticket):
        self.sync, self.owner, self.ticket = sync, str(owner), ticket
        self.bound = self.closed = False
        self.reads = []

    def bind(self, root):
        check(root, self.owner, "archive root")
        self.bound = True

    def read(self, name, *, version):
        check(self.bound and not self.closed, True, "archive lifetime")
        objects = {MARKER: client.marker(self.owner), PHOTO: IMAGE}
        raw = objects[name]
        query = transaction("service_role", f"public.profile_archive_path('{self.ticket}','{name}')")
        for _ in range(2):  # Simulate the broker's checks on both sides of a read.
            check(self.sync(query), dict(path=f"{self.owner}/{name}", bytes=len(raw), version=version),
                  "ticket-bound archive")
        self.reads.append(name)
        return raw

    def release(self):
        self.closed = True


def process(sync):
    calls, readers = [], []

    def send(body):
        calls.append(json.loads(body)["model"])
        return profile_replay.send(body)

    def storage(owner, ticket):
        readers.append(SampleArchive(sync, owner, ticket))
        return readers[0]

    def preflight(*, photos):
        check(photos, True, "one frozen photo")

    start = perf_counter()
    store = profile_store.Store(WorkerDatabase(sync), pipeline=admission.US)
    result = profile_worker.run_once(store, storage, check=preflight,
                                    provider_factory=lambda verify: BedrockProvider(verify=verify, send=send))
    check(result["status"], "complete", "worker")
    check([result["claims"],result["questions"]], [1,1], "sealed claims")
    check(calls, ["us.openai.gpt-6-luna","us.openai.gpt-6.1-sol"], "simulated calls")
    reader, = readers
    check((reader.closed, reader.reads), (True, [MARKER,PHOTO]), "archive closed")
    check(store.guard(reader.ticket, "send"), False, "expired ticket")
    return reader.owner, perf_counter()-start


def summary(times):
    values = sorted(times)
    return {f"p{p}":round(values[ceil(len(times)*p/100)-1]*1000, 1) for p in (50,95,99,100)}


async def run(pool, total):
    async def sql(script):
        execute = await pool.get()
        try:
            return await execute(script)
        finally:
            pool.put_nowait(execute)

    loop = asyncio.get_running_loop()

    def sync(script):
        return asyncio.run_coroutine_threadsafe(sql(script),loop).result(timeout=90)

    accounts, dispatch = await setup(sql, total)
    # Drop a connection before commit. Budget and caller state must be intact.
    check(await sql(request(accounts[0]).removesuffix('commit;')+'rollback;'), 'queued', 'rollback')
    check(await sql(app(accounts[0], 'status')), 'absent', 'no orphan')
    started = perf_counter()
    replies, times = await burst(sql, [request(a) for a in accounts])
    first = Counter(replies)
    check(first, Counter(queued=min(total,admission.CAPACITY),
                         unavailable=max(0,total-admission.CAPACITY)), "burst")
    queued = [a for a,r in zip(accounts,replies) if r=='queued']
    waiting = [a for a,r in zip(accounts,replies) if r=='unavailable']
    worker_times, completed, wave_sizes = [], set(), []
    review_times, full_times = [], []
    neighbors = {a[0]:accounts[(i+1)%total] for i,a in enumerate(accounts)}
    while queued:
        if wave_sizes:
            retried, _ = await burst(sql, [request(a) for a in queued])
            check(Counter(retried), {"queued":len(queued)}, "backpressure retry")
        # Re-send every request as if the acceptance response was lost.
        duplicates, _ = await burst(sql, [request(a) for a in queued])
        check(Counter(duplicates), {"queued":len(queued)}, "lost acknowledgement")
        for i in range(0,len(queued),WORKERS):
            group = queued[i:i+WORKERS]
            for _ in group:
                # Advance only the dispatcher's prior-signal timestamp, never
                # the authorization, submission, lease, queue or completion state.
                await sql("update private.campus_profile_dispatch set last_signal=now()-interval '60 seconds' where singleton")
                check(await sql(dispatch), True, "one launch credit")
            jobs = await asyncio.gather(*[asyncio.to_thread(process, sync) for _ in group])
            for owner, dur in jobs:
                check(owner in completed,False,"no replay")
                completed.add(owner)
                worker_times.append(dur)
        wave_sizes.append(len(queued))
        check(completed, {a[0] for a in accounts if a not in waiting}, "unique owners")
        read_start = perf_counter()
        checks, ends = await burst(sql, [review(a,neighbors[a[0]]) for a in queued])
        review_times.extend(t-read_start for t in ends)
        full_times.extend(t-started for t in ends)
        check(all(r==["complete",True,True] for r in checks), True, "receipt and owner isolation")
        check(await sql(request(queued[0])), "complete", "lost publication acknowledgement")
        queued, waiting = waiting[:admission.CAPACITY], waiting[admission.CAPACITY:]

    check(await sql(dispatch), False, "drained")
    counts = await sql("""select json_build_array(
        (select count(*) from private.campus_profile_runs where state='complete' and ticket is null),
        (select count(*) from private.personality_claim_reports),
        (select count(*) from private.personality_claims),
        (select count(*) from private.personality_questions),
        (select count(*) from private.personality_jobs where completed_at is not null),
        (select sum(reserved_calls) from private.campus_profile_consent),
        (select sum(submitted) from private.campus_profile_consent),
        (select sum(attempts) from private.campus_profile_consent),
        (select remaining from private.campus_profile_dispatch),
        (select jobs_left+calls_left from private.campus_profile_budget)
        ) as v""")
    check(counts, [total]*5+[3*total,2*total,total,0,0], "final ledger")
    return dict(server=await sql("select current_setting('server_version') as v"),
                sessions=pool.qsize(), clients=total, workers=WORKERS, first_burst=first,
                admission_ms=summary([t-started for t in times]), waves=wave_sizes,
                worker_elapsed_ms=summary(worker_times), review_burst_ms=summary(review_times),
                burst_to_readback_ms=summary(full_times), elapsed_seconds=round(perf_counter()-started,2),
                retries_after_backpressure=first["unavailable"], lost_acceptance_retries=total,
                committed_profiles=counts[0], claims=counts[2], questions=counts[3], owner_reads=total,
                cross_account_checks=total, reserved_calls=counts[5], simulated_calls=counts[6],
                live_calls=0, unconsumed_launch_credits=counts[8], live_tickets=0)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pg-bin", type=Path)
    mode.add_argument("--pglite", type=Path)
    parser.add_argument("--smoke", action="store_true", help="Four profiles instead of 1,000")
    args = parser.parse_args()
    async with admission.local_database(args) as pool:
        with (open(os.devnull,"w") as sink, redirect_stdout(sink),
              patch("socket.socket.connect", side_effect=AssertionError("network disabled")),
              patch("subprocess.Popen", side_effect=AssertionError("subprocess disabled")),
              patch.object(profile_worker.profile_job.prep.shutil, "which", return_value=None)):
            result = await run(pool, WORKERS if args.smoke else admission.OWNERS)
    print(json.dumps(dict(engine="pglite" if args.pglite else "postgres", **result),indent=2))


if __name__ == "__main__":
    asyncio.run(main())
