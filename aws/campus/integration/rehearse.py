"""Single ephemeral AWS integration check. The only inputs are bundled synthetic records."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic

import psycopg
import campus_profile
import check as artflow

HERE = Path(__file__).resolve().parent
GUARD = "select dispatch.guard(%s,%s,%s,%s)"


def require(value, message):
    if not value:
        raise RuntimeError(message)


@contextmanager
def postgres():
    """No external connection config or listeners. Enforce a task-private socket."""
    forbidden = {"DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "OPENAI_API_KEY",
                 "WRITTEN_DATABASE_URL", "WRITTEN_PET_API_KEY", "WRITTEN_ORIGIN_API_KEY"}
    require(not (forbidden & os.environ.keys()) and not any(k.startswith("PG") for k in os.environ),
            "unexpected credentials or PostgreSQL config")
    require(sys.platform == "linux" and os.getuid() != 0, "expected non-root Linux")
    with TemporaryDirectory(prefix="written-", dir="/tmp") as root:
        def pg(*cmd):
            subprocess.run(cmd, check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        data = root + "/db"
        pg("initdb", "-D", data, "-U", "check_admin", "-E", "UTF8", "--locale=C.UTF-8",
           "--auth-local=trust", "--auth-host=reject", "--no-sync")
        pg("pg_ctl", "-D", data, "-l", root + "/pg.log", "-o",
           f"-k {root} -c listen_addresses='' -c unix_socket_permissions=0700 -c max_connections=24", "-w", "start")
        try:
            dsn = f"host={root} user=check_admin"
            with psycopg.connect(dsn + " dbname=postgres", autocommit=True) as db:
                db.execute("create database written_rehearsal")
            yield dsn + " dbname=written_rehearsal"
        finally:
            pg("pg_ctl", "-D", data, "-m", "immediate", "-w", "stop")


def lease(dsn, owner, reply, revision):
    """Run an aborted first attempt, a parallel contender and an expired callback."""
    identity = owner, reply, revision
    with psycopg.connect(dsn) as db:
        db.execute("set local written.integration = 'disposable'")
        db.execute((HERE / "leases.sql").read_text())
        require(not db.execute("select * from dispatch.take()").fetchone(), "unrouted job claimed")
        db.execute("insert into dispatch.routes(owner,import_id,revision) values(%s,%s,%s)", identity)

    take = "select * from dispatch.take()"
    with artflow.session(dsn, "written_inference_check") as db:
        first, = db.execute(take).fetchall()
        require(first[:3] == identity and first[4] == 1, "initial claim mismatch")
        with artflow.session(dsn, "written_inference_check") as rival:
            rival.execute("set local lock_timeout='1s'")
            require(not rival.execute(take).fetchall(), "parallel duplicate claim")
    with psycopg.connect(dsn) as db:
        require(not db.execute(take).fetchall(), "unexpired lease stolen")
        db.execute("update dispatch.routes set expires=clock_timestamp()-interval '1 second' where owner=%s", (owner,))
    with artflow.session(dsn, "written_inference_check") as db:
        current, = db.execute(take).fetchall()
        require(current[:3] == identity and current[4] == 2 and current[3] != first[3], "missing replacement")
        require(not db.execute(GUARD, first[:4]).fetchone()[0], "stale lease accepted")
        require(db.execute(GUARD, current[:4]).fetchone()[0], "heartbeat refused")
    return current[:4]


@contextmanager
def heartbeat(dsn, ticket):
    done, lost = Event(), Event()

    def renew():
        require(not lost.is_set(), "lease lost")
        with artflow.session(dsn, "written_inference_check") as db:
            require(db.execute(GUARD, ticket).fetchone()[0], "revision changed")
        return True

    def monitor():
        while not done.wait(30):
            try:
                renew()
            except Exception:
                lost.set()
                return

    thread = Thread(target=monitor, daemon=True)
    thread.start()
    try:
        yield renew
    finally:
        done.set()
        thread.join(timeout=6)
        require(not thread.is_alive() and not lost.is_set(), "lease heartbeat failed")


def pipeline(dsn, live, remote=None):
    require(remote is None or live is False, "hosted replay requires offline providers")
    summary = {}
    expected = {}

    def records(owner, reply):
        expected_rows = campus_profile.records(owner, reply)
        if remote is None:
            return expected_rows
        rows = remote.records(owner, reply)
        require(sorted(rows, key=lambda r: r["source"]) == sorted(expected_rows, key=lambda r: r["source"]),
                "unexpected replay records")
        return rows

    def infer(owner, import_id, revision):
        require(not expected, "duplicate profile call")
        ticket = lease(dsn, owner, import_id, revision)
        with heartbeat(dsn, ticket) as check, psycopg.connect(dsn, autocommit=True) as db:
            report = campus_profile.run(owner_id=owner, import_id=import_id, revision=revision,
                                        db=db, before_send=check, live=live)
        if remote is not None:
            remote.profile(deepcopy(report))
        expected.update(owner=owner, reply=import_id, revision=revision, digest=report["digest"], ticket=ticket)
        summary.update(report["summary"])

        def commit(db):
            db.execute("select source from public.source_connections where user_id=%s order by source for update",
                       (owner,)).fetchall()
            require(db.execute(GUARD, ticket).fetchone()[0], "stale publication")
        return dict(report, before_publish=commit)

    art = artflow.run(dsn, profile=infer, records=records, remote=remote)
    with psycopg.connect(dsn) as db:
        require(not db.execute(GUARD, expected["ticket"]).fetchone()[0], "replayed completion")
        require(not db.execute("select * from dispatch.take()").fetchall(), "requeued completion")
        row = db.execute("""
            select j.import_id,j.revision,r.prediction_sha256,
                   (select count(*) from private.personality_claims c where c.user_id=j.user_id)
            from private.personality_jobs j join private.personality_claim_reports r
              using (user_id,import_id,revision)
            where j.user_id=%s and j.completed_at is not null
        """, (expected["owner"],)).fetchone()
        require(row == (expected["reply"], expected["revision"], expected["digest"], summary["claims"]),
                "saved report differs from signed report")
        require(db.execute("select count(*) from dispatch.routes").fetchone()[0] == 0, "remaining grant")
    return dict(profile=summary, artwork=art, concurrentClaimsRejected=1, staleLeaseRejected=True,
                signedClaimsReadBack=True, completedLeaseRetired=True)


def timeout(*_):
    raise TimeoutError("task deadline")


def main(args):
    if args not in (["offline"], ["bedrock"]):
        return 2
    mode = args[0]
    os.umask(0o077)
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(360 if mode == "bedrock" else 150)
    begin = monotonic()
    try:
        with postgres() as dsn:
            report = pipeline(dsn, mode == "bedrock")
        report.update(status="ok", mode=mode, elapsedMs=round((monotonic()-begin)*1000))
        print(json.dumps(report, separators=(",", ":")))
        return 0
    except Exception as exc:
        # Never log database records, prompts or provider error messages.
        frame = exc.__traceback__
        while frame.tb_next:
            frame = frame.tb_next
        print(json.dumps(dict(status="failed", mode=mode, error=type(exc).__name__,
                              file=Path(frame.tb_frame.f_code.co_filename).name, line=frame.tb_lineno,
                              sqlstate=getattr(exc, "sqlstate", None))))
        return 1
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
