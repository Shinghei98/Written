"""One profile per process. Optional event slots fork a fresh child for each job."""
from __future__ import annotations

from contextlib import closing, redirect_stderr, redirect_stdout, suppress
import json
import os
import signal
import sys
from threading import Event, Thread, active_count
from time import monotonic, sleep
from uuid import UUID

import psycopg

from bedrock_provider import BedrockError, BedrockProvider
from private_storage import StorageFailure
import anchor_review
import profile_job
import profile_replay
from profile_storage import ProfileStorage
from profile_store import connect
import smoke
from written_ontology.sol_pipeline import MODEL

# The US Runtime quotas combine input and output. Mantle meters them separately.
PIPELINE, QUOTAS = {
    "gpt-6.2-sol": ("campus-v1", {"sol": ("L-90349BF7", "L-E07C0CD5"), "luna": ("L-2BB94F7C", "L-C587712D")}),
    "gpt-6.1-sol": ("campus-us-sol61", {"sol": ("L-8C5F762B",), "luna": ("L-AB39D760",)}),
}[MODEL]


class Withdrawn(Exception):
    pass


def quota_check(client, *, photos):
    """Block before spending on photos if the final investigation can't run at all."""
    for lane in (("sol", "luna") if photos else ("sol",)):
        for code in QUOTAS[lane]:
            value = client.get_service_quota(ServiceCode="bedrock", QuotaCode=code)["Quota"]
            if (value.get("QuotaCode") != code or type(value.get("Value")) not in (int, float)
                    or not value["Value"] > 0):
                raise BedrockError("quota")


def preflight(*, photos):
    import botocore.session
    from botocore.config import Config
    creds = smoke.task_credentials()
    # Synchronous botocore clients expose close(), not a context manager.
    with closing(botocore.session.get_session().create_client(
        "service-quotas", region_name=smoke.REGION, aws_access_key_id=creds.access_key,
        aws_secret_access_key=creds.secret_key, aws_session_token=creds.token,
        config=Config(connect_timeout=5, read_timeout=8, retries={"total_max_attempts": 2},
                      ignore_configured_endpoint_urls=True),
    )) as client:
        quota_check(client, photos=photos)


def run_once(store, storage_factory, *, provider_factory=BedrockProvider, check=preflight, stop=None,
             heartbeat=30, take=None):
    stop = stop or Event()
    if stop.is_set():
        return {"status": "stopped"}
    job = store.take() if take is None else take()
    if job is None:
        return {"status": "idle"}
    ticket = UUID(job["ticket"])
    end, lost = Event(), Event()
    storage = None

    def guard(action="current", phase=None):
        if stop.is_set() or lost.is_set() or store.guard(ticket, action, phase) is not True:
            lost.set()
            raise Withdrawn()
        return True

    def renew():
        while not end.wait(heartbeat):
            try:
                guard("refresh")
            except Exception:
                lost.set()
                return

    thread = Thread(target=renew, daemon=True)
    thread.start()
    try:
        data = job["data"]
        if data.get("pipeline") != PIPELINE:
            raise Withdrawn()
        guard()
        source = data.get("kind") == "source"
        if (source or "anchors" in data) and PIPELINE != "campus-us-sol61":
            raise Withdrawn()
        # The existing photos switch checks both Luna and Sol quotas.
        check(photos=source or "anchors" in data or bool(data["versions"]))
        provider = provider_factory(verify=lambda: guard("send"))
        if source:
            report = anchor_review.generate_source(data, provider, guard)
        else:
            storage = storage_factory(UUID(data["owner"]), ticket)
            report = profile_job.generate(data, storage, provider, guard, lambda p: guard("phase", int(p)),
                                          directory=store.directory(ticket))
        end.set()
        thread.join()
        guard()
        if store.complete(ticket, report) is not True:
            raise Withdrawn()
        return dict(status="complete", claims=0 if source else len(report["claims"]),
                    questions=len(report["questions"]), usage=provider.metrics())
    except BaseException:
        # A lost commit response may mean success. Hold only the still-active ticket.
        # A failed hold leaves an expiring lease. Never re-run a paid step blindly.
        lost.set()
        with suppress(Exception):
            store.guard(ticket, "hold")
        raise
    finally:
        end.set()
        thread.join()
        if storage is not None:
            storage.release()


# No pool settings = the original one-shot behavior. Never interpret a
# partial or incorrect event binding as permission to use the ordinary lane.
def event_settings(env, ref):
    keys = ("WRITTEN_PROFILE_POOL", "WRITTEN_PROFILE_POOL_ID", "WRITTEN_PROFILE_POOL_MINUTES")
    if not any(k in env for k in keys):
        return None
    if (env.get(keys[0]) != "event-v1" or PIPELINE != "campus-us-sol61"
            or ref not in ("fwnezkbesjoazlpaflbq", profile_replay.PROJECT)):
        raise ValueError("invalid-profile-pool")
    event_id = UUID(env.get(keys[1], ""))
    minutes = int(env.get(keys[2], ""))
    if (not event_id.int or str(event_id) != env[keys[1]]
            or not 45 <= minutes <= 90 or str(minutes) != env[keys[2]]):
        raise ValueError("invalid-profile-window")
    return event_id, minutes


def await_job(store, event_id, take_until, stop):
    # Never hold an open transaction, archive handle or lease while idle.
    while not stop.is_set() and monotonic() < take_until:
        job = store.pool_take(event_id)
        if job != {}:  # None means the event has closed.
            return job
        stop.wait(2)
    return None


def isolated_turn(process, stop):
    """The supervisor never connects to Postgres or sees a student's payload."""
    if active_count() != 1:
        raise RuntimeError("unexpected-pool-thread")
    pid = os.fork()
    if not pid:
        # No interpreter teardown in the child. All scoped storage, heartbeat
        # and database cleanup finish inside process() before exit.
        code = 1
        try:
            result = guarded(process)
            if result["status"] in ("idle", "stopped"):
                code = 0
            else:
                # Only the same vetted fields as the single-job entrypoint.
                os.write(1, (json.dumps(result, separators=(",", ":")) + "\n").encode())
                if result["status"] == "complete":
                    code = 10
        finally:
            os._exit(code)
    # GNU timeout also bounds the entire process group. Forward a stop sent
    # only to the supervisor and always reap the child before leaving.
    sent = False
    while True:
        finished, status = os.waitpid(pid, os.WNOHANG)
        if finished:
            return os.waitstatus_to_exitcode(status)
        if stop.is_set() and not sent:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
            sent = True
        sleep(0.2)


def run_pool(process, take_until, stop):
    completed = 0
    while not stop.is_set() and monotonic() < take_until:
        code = isolated_turn(process, stop)
        if code == 0:
            break
        if code != 10:  # Child failure, including uncertain sends, retires this slot.
            return dict(status="held", stage="pool", completed=completed)
        completed += 1
    return dict(status="idle", completed=completed)


def run_task():
    if (sys.platform != "linux" or os.getuid() == 0 or
            os.environ.get("AWS_EXECUTION_ENV") != "AWS_ECS_FARGATE" or
            os.environ.get("AWS_REGION") != smoke.REGION or
            os.environ.get("WRITTEN_PROFILE_MODE") != PIPELINE or
            any(k.startswith("PG") for k in os.environ) or
            any(k in os.environ for k in ("SUPABASE_SERVICE_ROLE_KEY", "OPENAI_API_KEY",
                "WRITTEN_DATABASE_URL", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"))):
        raise RuntimeError("unsafe-environment")
    ref = os.environ.pop("WRITTEN_PROFILE_REF")
    simulated = profile_replay.validate(ref, PIPELINE, os.environ.get("WRITTEN_PROFILE_REPLAY"))
    host = os.environ.pop("WRITTEN_PROFILE_POOLER")
    password = os.environ.pop("WRITTEN_PROFILE_PASSWORD")
    anon = os.environ.pop("WRITTEN_PROFILE_ANON")
    os.environ["WRITTEN_SOL_WORKERS"] = "4"
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    event = event_settings(os.environ, ref)

    def process():
        with connect(ref, host, password, pipeline=PIPELINE) as store:
            def reader(verify):
                return BedrockProvider(verify=verify, send=profile_replay.send if simulated else None)

            take = None
            if event:
                take = lambda: await_job(store, event[0], take_until, stop)
            result = run_once(store, lambda owner, ticket: ProfileStorage(ref, owner, ticket, anon),
                              provider_factory=reader, stop=stop, take=take)
            return dict(result, transport="simulated" if simulated else "bedrock", pipeline=PIPELINE)

    if event is None:
        return process()
    # Reserve the final fifteen minutes for a currently authorized attempt.
    take_until = monotonic() + (event[1] - 15) * 60
    return run_pool(process, take_until, stop)


def guarded(process):
    # Helper modules may print private validation details. Emit only fixed codes,
    # aggregate counts and vetted provider metadata from this one-process boundary.
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        try:
            outcome = process()
        except BedrockError as error:
            outcome = dict(status="held", stage="provider", code=error.code, http=error.status,
                           ambiguous=error.ambiguous, request_id=error.request_id, retry_after=error.retry_after)
        except Withdrawn:
            outcome = dict(status="held", stage="authorization")
        except StorageFailure as error:
            allowed = {"http-403", "http-401", "http-502", "http-500", "http-404", "object-digest",
                       "http-503", "certificate", "connection", "object-size", "storage-unbound"}
            outcome = dict(status="held", stage="archive", code=str(error) if str(error) in allowed else "other")
        except psycopg.Error as error:
            code = error.sqlstate if error.sqlstate in {"42501","42883","28000","28P01","42P01","P0001"} else None
            outcome = dict(status="unconfirmed", stage="database", code=code)
        except Exception:
            outcome = dict(status="held", stage="worker")
    return outcome


def main():
    os.umask(0o077)
    outcome = guarded(run_task)
    print(json.dumps(outcome, separators=(",", ":")), flush=True)
    return 0 if outcome["status"] in {"idle", "complete"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
