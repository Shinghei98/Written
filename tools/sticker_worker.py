"""Run one serial, independently scalable artwork queue on Mac or Linux."""
from __future__ import annotations

import argparse
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
from time import monotonic
from uuid import UUID, uuid4


class ArchiveDenied(PermissionError):
    """The archive broker returned HTTP 403 for this specific ticket."""


class Withdrawn(Exception):
    """A ticket expired or the owner withdrew or changed the inputs."""


MAX_BATCH = 16
# Both database leases last 15 minutes. Allow time to release a failed lease.
JOB_TIMEOUT = 14 * 60


def read_archive(project, ticket, name):
    if not re.fullmatch(r"[a-z0-9]{20}", project) or not isinstance(ticket, UUID):
        raise ValueError("invalid-project-or-ticket")
    # A fixed HTTPS destination, no redirects, no reusable storage credentials.
    conn = HTTPSConnection(project + ".supabase.co", timeout=35)
    try:
        conn.request("POST", "/functions/v1/pet-archive", body=b"", headers={
            "x-written-ticket": str(ticket), "x-written-file": name})
        with conn.getresponse() as reply:
            if reply.status == 403:
                raise ArchiveDenied("archive-denied")
            if reply.status != 200:
                raise OSError("archive-unavailable")
            raw = reply.read(2 * 1024 * 1024 + 1)
            if not 0 < len(raw) <= 2 * 1024 * 1024:
                raise ValueError("archive-size")
            return raw
    finally:
        conn.close()


def pet_once(connect, project, artist, read=read_archive):
    from pet_artist import PetReferenceError
    from pet_reference import select_reference

    with connect() as db:
        job = db.execute("select * from private.lease_pet_art()").fetchone()
    if not job:
        return False
    ticket, profiles = job

    def verify():
        with connect() as db:
            if db.execute("select private.pet_ticket_current(%s)", (ticket,)).fetchone() != (True,):
                raise Withdrawn()

    def finish(result, png=None):
        with connect() as db:
            return db.execute("select private.finish_pet_art(%s,%s,%s)",
                              (ticket, result, png)).fetchone() == (True,)

    def download(name):
        try:
            return read(project, ticket, name)
        except ArchiveDenied:
            # A withdrawal between pages is expected. A denied current ticket
            # is a broker failure and must never turn into a description.
            verify()
            raise

    try:
        try:
            reference = select_reference(profiles, download)
        except ValueError as error:
            raise PetReferenceError("invalid-archive") from error
        if reference is None:
            return finish("unavailable")
        description, photo = reference
        png = artist.render(description, photo, verify)
        return finish("portrait" if photo is not None else "description", png)
    except Withdrawn:
        # A new owner decision invalidates this ticket, even across workers.
        return False
    except PetReferenceError:
        return finish("unavailable")
    except Exception:
        finish("retry")
        raise


def check_pet_service(connect, project, artist):
    """Probe only metadata and a fictional ticket. Leasing would open enrollment."""
    with connect() as db:
        # Check the actual login. A misconfigured server must never offer a button
        # when its worker can take jobs but cannot verify or publish them.
        ready = db.execute("""
            select has_schema_privilege(current_user, 'private', 'usage')
               and has_function_privilege(current_user,'private.lease_pet_art()','execute')
               and has_function_privilege(current_user,'private.pet_ticket_current(uuid)','execute')
               and has_function_privilege(current_user,'private.finish_pet_art(uuid,text,bytea)','execute')
               and not has_function_privilege(current_user,'private.lease_origin_art()','execute')
               and not has_function_privilege(current_user,'private.origin_ticket_current(uuid)','execute')
               and not has_function_privilege(current_user,'private.finish_origin_art(uuid,text,bytea)','execute')
               and not has_function_privilege(current_user,'private.fail_origin_art(uuid)','execute')
        """).fetchone()
        if ready != (True,):
            raise PermissionError("missing-pet-grants")
    try:
        read_archive(project, uuid4(), f"chewy_orders__{str(uuid4()).upper()}__manifest.json.gz")
    except ArchiveDenied:
        pass  # The broker rejected a well-formed, nonexistent ticket.
    else:
        raise PermissionError("unexpected-broker-response")
    artist.check_access()


class PetConsumer:
    """One consumer for all authorized owners. Never keep a pet or ticket between calls."""

    def __init__(self, connect, project, key, stop=None):
        from pet_artist import PetArtist
        self.connect, self.project = connect, project
        self.artist = PetArtist(key)
        self.recheck_at = None
        self.stop = stop

    def check(self):
        check_pet_service(self.connect, self.project, self.artist)
        self.recheck_at = monotonic() + 600

    def __call__(self):
        if self.recheck_at is None or monotonic() >= self.recheck_at:
            self.check()
        if self.stop is not None and self.stop.is_set():
            return False
        try:
            return pet_once(self.connect, self.project, self.artist)
        except Exception:
            # Check credentials and endpoints again before leasing the next owner.
            self.recheck_at = None
            raise


class OriginConsumer:
    def __init__(self, connect, key):
        from origin_art_worker import Editions, Illustrator
        self.connect = connect
        self.editions = Editions()
        self.artist = Illustrator(key)

    def check(self):
        """Verify the production stamp lane without leasing a city or calling an artist."""
        from pet_artist import check_model_access
        with self.connect() as db:
            ready = db.execute("""
                select has_schema_privilege(current_user,'private','usage')
                   and has_function_privilege(current_user,'private.lease_origin_art()','execute')
                   and has_function_privilege(current_user,'private.origin_ticket_current(uuid)','execute')
                   and has_function_privilege(current_user,'private.finish_origin_art(uuid,text,bytea)','execute')
                   and has_function_privilege(current_user,'private.fail_origin_art(uuid)','execute')
                   and not has_function_privilege(current_user,'private.lease_pet_art()','execute')
                   and not has_function_privilege(current_user,'private.pet_ticket_current(uuid)','execute')
                   and not has_function_privilege(current_user,'private.finish_pet_art(uuid,text,bytea)','execute')
            """).fetchone()
            if ready != (True,):
                raise PermissionError("invalid-origin-grants")
        check_model_access(self.artist.key, self.artist.reader, self.artist.artist)

    def __call__(self):
        from origin_art_worker import ArtError, process_one
        try:
            return process_one(self.connect, self.editions, self.artist)
        except ArtError as exc:
            if exc.args == ("no-current-demand",):
                # process_one has already released the superseded ticket.
                return False
            raise


def consumer(queue, connect, project, key, stop=None):
    if not key or not key.strip() or not re.fullmatch(r"[a-z0-9]{20}", project):
        raise ValueError("missing-worker-configuration")
    if queue == "pet":
        return PetConsumer(connect, project, key, stop)
    if queue == "origin":
        return OriginConsumer(connect, key)
    raise ValueError("unknown-sticker-queue")


def run(queue, work, stop, log):
    while not stop.is_set():
        try:
            if work():
                log(queue, "job closed")
                continue
        except Exception as exc:
            # No SQL text, image data, provider message, filename or identity.
            log(queue, "job delayed", type(exc).__name__)
            stop.wait(20)
            continue
        stop.wait(5 if queue == "pet" else 20)


def drain(work, stop, limit):
    """Bound each invocation. Never wait for new jobs or replay an ambiguous failure."""
    if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
        raise ValueError("invalid-batch-limit")

    def timeout(*_):
        raise TimeoutError("job-deadline")

    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        for closed in range(limit):
            if stop.is_set():
                return closed, "stopped"
            signal.alarm(JOB_TIMEOUT)
            try:
                accepted = work()
            finally:
                signal.alarm(0)
            # Empty queue, superseded input and a lost publication race are
            # all safe exits. Count only transactions the database accepted.
            if accepted is not True:
                return closed, "stopped" if stop.is_set() else "no-current-job"
        return limit, "limit"
    finally:
        signal.signal(signal.SIGALRM, previous)


def start_pet(connect, project, log):
    """Optional companion to the existing Mac pilot. Never inherit an inference key."""
    from origin_art_worker import _key
    stop = threading.Event()
    try:
        key = _key("WRITTEN_PET_API_KEY")
        if not key:
            log("Pet art generation disabled: no dedicated key")
            return stop
        work = consumer("pet", connect, project, key, stop)
    except Exception:
        log("Pet art configuration unavailable")
        return stop
    threading.Thread(target=run, args=("pet", work, stop, log), name="pet-art", daemon=True).start()
    return stop


def configuration(queue, mac_pilot=None, *, stop=None):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    if mac_pilot is not None:
        # Use the existing Mac project binding without starting inference, the
        # city worker or another per-owner watcher. No owner data leaves here.
        from origin_art_worker import _key
        scope = mac_pilot / "scope.json"
        if (queue != "pet" or scope.is_symlink() or scope.stat().st_mode & 0o077
                or mac_pilot.stat().st_mode & 0o077):
            raise ValueError("invalid-pilot")
        project = json.loads(scope.read_bytes())["project"]
        if not re.fullmatch(r"[a-z0-9]{20}", project):
            raise ValueError("invalid-project")
        key = _key("WRITTEN_PET_API_KEY")
        dsn = _key("WRITTEN_PET_DATABASE_URL") or _key("WRITTEN_DATABASE_URL")
    else:
        url = os.environ["SUPABASE_URL"].rstrip("/")
        match = re.fullmatch(r"https://([a-z0-9]{20})[.]supabase[.]co", url)
        if not match:
            raise ValueError("invalid-project")
        project = match[1]
        key = os.getenv("WRITTEN_" + queue.upper() + "_API_KEY")
        dsn = os.environ["WRITTEN_DATABASE_URL"]
    if not key or not key.strip():
        raise SystemExit("Missing WRITTEN_" + queue.upper() + "_API_KEY")
    if not dsn:
        raise SystemExit("Missing worker database configuration")
    config = conninfo_to_dict(dsn)
    host = config.get("host", "")
    if not (host == "db." + project + ".supabase.co" or
            re.fullmatch(r"[a-z0-9-]+[.]pooler[.]supabase[.]com", host)
            and config.get("user", "").endswith("." + project)):
        raise ValueError("different-database-and-storage")

    def connect():
        return psycopg.connect(dsn, prepare_threshold=None, connect_timeout=12, gssencmode="disable",
                               sslmode="verify-full", sslrootcert=config.get("sslrootcert", "system"))

    return consumer(queue, connect, project, key, stop)


def pet_launch_agent(private):
    """Print a user-local Mac service definition. No credentials in its arguments."""
    import plistlib
    private = private.resolve(strict=True)
    script = Path(__file__).resolve()
    return plistlib.dumps(dict(
        Label="com.written.pet-art",
        ProgramArguments=[sys.executable, "-B", "-u", str(script), "pet", "--mac-pilot", str(private)],
        WorkingDirectory=str(script.parents[1]), RunAtLoad=True, KeepAlive=True,
        ThrottleInterval=60, Umask=0o077,
        StandardOutPath=str(private / "pet-art.log"), StandardErrorPath=str(private / "pet-art.err")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queue", choices=("origin", "pet"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Lease live work. A pet poll also advertises availability.")
    mode.add_argument("--drain", metavar="LIMIT", type=int, choices=range(1, MAX_BATCH + 1),
                      help=f"Close up to {MAX_BATCH} live jobs. Exit immediately when no job is current.")
    mode.add_argument("--check", action="store_true",
                      help="Check queue grants and model access without advertising or leasing")
    mode.add_argument("--launch-agent", action="store_true",
                      help="Print the Mac pet LaunchAgent without starting a service")
    parser.add_argument("--mac-pilot", type=Path, metavar="PRIVATE",
                        help="Use the existing private Mac project and dedicated pet key")
    args = parser.parse_args()
    if args.queue != "pet" and args.mac_pilot:
        parser.error("--mac-pilot is for the pet worker")
    if args.launch_agent:
        if not args.mac_pilot:
            parser.error("--launch-agent requires pet --mac-pilot PRIVATE")
        sys.stdout.buffer.write(pet_launch_agent(args.mac_pilot))
        return
    os.umask(0o077)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    try:
        work = configuration(args.queue, args.mac_pilot, stop=stop)
        if args.check:
            work.check()
            checks = "Pet grants, broker rejection" if args.queue == "pet" else "Origin grants"
            print(checks + " and model access verified. No jobs or images requested.")
        elif args.once or args.drain is not None:
            closed, reason = drain(work, stop, args.drain or 1)
            if args.once:
                print("Job closed" if closed else "No current job")
            else:
                print(json.dumps(dict(queue=args.queue, closed=closed, reason=reason)))
        else:
            run(args.queue, work, stop, lambda *args: print(*args, flush=True))
    except Exception as exc:
        raise SystemExit("Sticker worker unavailable: " + type(exc).__name__) from None


if __name__ == "__main__":
    main()
