"""Offline failure and restore drill using real profile functions and synthetic data only."""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from subprocess import Popen, PIPE
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID, uuid4
from zipfile import ZipFile

import rehearse_processing as processing
from bedrock_provider import BedrockError
from rehearse_admission import US, app, transaction

# In a restored database no recovered launch credits, spending balances or
# tickets are trustworthy. A paused route still belongs to the cloud.
FENCE = """
    begin;
    update private.campus_profile_dispatch
        set enabled_until=clock_timestamp(),remaining=0,last_tick=null;
    update private.sticker_dispatch_config
        set enabled_until=clock_timestamp(),pet_checked_until=null,last_tick=null,
            pet_leases_left=0,origin_leases_left=0;
    update private.pet_art_service set until_at=clock_timestamp();
    update private.campus_profile_routes set paused=true;
    update private.campus_profile_budget set jobs_left=0,calls_left=0;
    update private.campus_profile_runs
        set state='held',ticket=null,expires=null,pinned=null
        where state in ('queued','running');
    commit;"""

TAKE = transaction("written_profile_worker", f"private.campus_profile_take('{US}') - 'data'")


def digest(data):
    return sha256(data).hexdigest()


class RestoredArchive(processing.SampleArchive):
    """Read actual restored bytes through the profile ticket's pinned metadata."""

    def __init__(self, sync, owner, ticket, objects):
        super().__init__(sync, owner, ticket)
        self.objects = objects

    def read(self, name, *, version):
        if not self.bound or self.closed or name not in (processing.MARKER, processing.PHOTO):
            raise PermissionError("archive scope")
        query = transaction("service_role", f"public.profile_archive_path('{UUID(str(self.ticket))}','{name}')")
        record = self.sync(query)
        path = f"{self.owner}/{name}"
        if not record or record["path"] != path or record["version"] != version:
            raise PermissionError("archive scope")
        data = self.objects[path]
        if record["bytes"] != len(data) or self.sync(query) != record:
            raise PermissionError("stale object")
        self.reads.append(name)
        return data


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == US,
            "use the documented offline US fixture")
class Recovery(TestCase):
    def setUp(self):
        bridge = Path(__file__).with_name("snapshot.mjs")
        library = Path(os.environ["WRITTEN_PGLITE"]).resolve(strict=True)
        self.node = Popen(["node", bridge, library], text=True, stdin=PIPE, stdout=PIPE,
                          env={"PATH": os.environ["PATH"], "LC_ALL": "C"})
        self.addCleanup(self.close)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no external commands")))
        self.enterContext(patch.object(processing.profile_worker.profile_job.prep.shutil, "which",
                                       return_value=None))

        async def execute(statement):
            return self.sql(statement)

        with patch.object(processing.admission, "OWNERS", 7):
            self.cohort, self.dispatch = asyncio.run(processing.setup(execute, 7))

    def close(self):
        self.node.stdin.close()
        try:
            self.node.wait(timeout=15)
        finally:
            if self.node.poll() is None:
                self.node.kill()
                self.node.wait()
            self.node.stdout.close()

    def sql(self, query="", **controls):
        self.node.stdin.write(json.dumps(dict(query=query, **controls)) + "\n")
        self.node.stdin.flush()
        result = json.loads(self.node.stdout.readline())
        if "error" in result:
            raise RuntimeError(result)
        return result["value"]

    def lease(self, account):
        self.assertEqual(self.sql(processing.request(account)), "queued")
        self.signal()
        ticket = UUID(self.sql(TAKE)["ticket"])
        self.assertIsNone(self.sql(TAKE), "another worker took the same job")
        self.assertTrue(self.sql(transaction("written_profile_worker",
                                             f"private.campus_profile_guard('{ticket}','current')")))
        record = self.sql(transaction("service_role",
            f"public.profile_archive_path('{ticket}','{processing.PHOTO}')"))
        self.assertEqual(record["path"], f"{account[0]}/{processing.PHOTO}")
        return ticket

    def signal(self):
        # Accelerate dispatch cadence, never extend consent or worker leases.
        self.sql("update private.campus_profile_dispatch set last_signal=now()-interval '61 seconds'")
        self.assertTrue(self.sql(self.dispatch))
        self.assertFalse(self.sql(self.dispatch))

    def stale(self, ticket):
        for action in ("current", "refresh", "send"):
            self.assertFalse(self.sql(transaction("written_profile_worker",
                                                  f"private.campus_profile_guard('{ticket}','{action}')")))
        self.assertIsNone(self.sql(transaction("service_role",
            f"public.profile_archive_path('{ticket}','{processing.PHOTO}')")))
        self.assertFalse(self.sql(transaction("written_profile_worker",
            f"private.campus_profile_complete('{ticket}','{{}}'::jsonb)")))

    def inventory(self):
        return self.sql("""select json_object_agg(name,json_build_array(owner_id,version,(metadata->>'size')::int))
            as v from storage.objects where bucket_id='library-photos'
              and owner_id in (select user_id::text from private.campus_profile_routes)""")

    def open_synthetic_art(self, account):
        from test_fixture import MIGRATIONS
        self.sql(next(MIGRATIONS.glob("0549_*.sql")).read_text())
        self.sql((Path(__file__).resolve().parents[1]/"dispatch"/"pilot_art.sql").read_text())
        self.sql(transaction("authenticated",
                             "(select payload from api.save_memory_hometown('St. Louis','US'))", account[0]))
        token = uuid4().hex + uuid4().hex
        self.sql(f"""insert into private.sticker_dispatch_config
            (token_sha,enabled_until,pet_checked_until,pet_leases_left,origin_leases_left)
            values(sha256(convert_to('{token}','UTF8')),now()+interval '1 hour',
                   now()+interval '30 minutes',1,2)""")
        self.assertEqual(self.sql(transaction("anon", f"public.written_sticker_dispatch('{token}')")),
                         {"pet": False, "origin": True})
        self.city = UUID(self.sql(transaction("origin_worker",
                             "(select ticket from private.lease_origin_art())")))
        self.assertTrue(self.sql(transaction("origin_worker",
                             f"private.origin_ticket_current('{self.city}')")))

    def assert_stopped(self, uninvited):
        self.assertFalse(self.sql(self.dispatch))
        self.assertFalse(self.sql(transaction("origin_worker",
                             f"private.origin_ticket_current('{self.city}')")))
        self.assertEqual(self.sql("""select json_build_array(
            private.campus_sticker_open('origin'),private.campus_sticker_open('pet'),
            pet_leases_left,origin_leases_left,
            exists(select from private.pet_art_service where until_at>now()))
            as v from private.sticker_dispatch_config"""), [False, False, 0, 0, False])
        self.assertIsNone(self.sql(TAKE))
        self.assertEqual(self.sql(processing.request(uninvited)), "denied")
        self.assertEqual(self.sql("""select json_build_array(
            (select count(*) from private.campus_profile_routes where not paused),
            (select count(*) from private.campus_profile_runs where state in ('running','queued')
                    or ticket is not null or expires is not null),
            (select remaining from private.campus_profile_dispatch),
            (select jobs_left+calls_left from private.campus_profile_budget)) as v"""), [0, 0, 0, 0])

    def erase(self, account):
        # The synthetic auth fixture has no account-deletion Edge Function or
        # Storage API. Remove both its records and its storage metadata explicitly.
        uid = UUID(account[0])
        self.sql(f"""begin;
            delete from storage.objects where owner_id='{uid}';
            delete from public.distilled_records where user_id='{uid}';
            delete from auth.users where id='{uid}';
            commit;""")
        for table in ("public.distilled_records", "public.source_connections", "private.personality_jobs",
                      "private.personality_photo_items", "private.campus_profile_routes",
                      "private.campus_profile_runs", "private.campus_profile_consent"):
            self.assertFalse(self.sql(f"select exists(select from {table} where user_id='{uid}') as v"))
        self.assertEqual(self.sql(app(account, "status")), "denied")

    def test_archive_loss_and_provider_faults(self):
        # Missing bytes before the first send may safely retry. Once a request
        # crosses the provider boundary a lost reply or rejection must be held.
        missing, throttled, timeout, incomplete = self.cohort[:4]
        self.assertEqual(self.sql(processing.request(missing)), "queued")
        self.signal()
        with (patch.object(processing, "SampleArchive", lambda *args: RestoredArchive(*args, {})),
              patch.object(processing.profile_replay, "send") as send, self.assertRaises(KeyError)):
            processing.process(self.sql)
        send.assert_not_called()
        self.assertEqual(self.sql(processing.request(missing)), "queued")
        self.signal()
        self.assertEqual(processing.process(self.sql)[0], missing[0])
        for account, failure in (
            (throttled, BedrockError("rejected", status=429, retry_after=30)),
            (timeout, BedrockError("timeout", ambiguous=True)),
            (incomplete, {"status": "incomplete"}),
        ):
            with self.subTest(outcome=type(failure).__name__):
                self.assertEqual(self.sql(processing.request(account)), "queued")
                self.signal()
                with (patch.object(processing.profile_replay, "send", side_effect=[failure]) as send,
                      self.assertRaises(BedrockError)):
                    processing.process(self.sql)
                send.assert_called_once()
                self.assertEqual(self.sql(processing.request(account)), "held")
                self.assertIsNone(self.sql(TAKE))
        self.assertEqual(self.sql("""select json_build_array(
            count(*) filter (where state='complete' and calls=2),
            count(*) filter (where state='held' and calls=1),
            count(*) filter (where ticket is not null),
            (select count(*) from private.personality_claim_reports)) as v
            from private.campus_profile_runs"""), [1, 3, 0, 1])

    def test_stop_restore_reconcile_and_resume(self):
        done, retry, uncertain, withdrawn, erased, blocked, late = self.cohort
        # Stop *new* admissions while finishing an already authorized grant.
        self.assertEqual(self.sql(processing.request(done)), "queued")
        self.sql("update private.campus_profile_budget set jobs_left=0")
        self.assertEqual(self.sql(processing.request(retry)), "unavailable")
        self.signal()
        self.assertEqual(processing.process(self.sql)[0], done[0])
        self.assertFalse(self.sql(self.dispatch))
        self.assertEqual(self.sql(processing.review(done, blocked)), ["complete", True, True])
        # Leave one spare signal per unsubmitted lease, as admission requires.
        self.sql("""update private.campus_profile_budget set jobs_left=6;
            update private.campus_profile_dispatch set remaining=10;""")

        self.open_synthetic_art(done)
        safe = self.lease(retry)
        paid = self.lease(uncertain)
        stopped = self.lease(withdrawn)
        removed = self.lease(erased)
        self.assertTrue(self.sql(transaction("written_profile_worker",
                                               f"private.campus_profile_guard('{paid}','send')")))
        after_backup = self.lease(late)
        # Independent database backup and immutable object snapshot. The manifest
        # originates outside the restored database, with versions and content hashes.
        backup = self.sql(action="backup")
        metadata = self.inventory()
        objects = {f"{uid}/{name}": value for uid, _ in self.cohort
                   for name, value in [(processing.MARKER, processing.client.marker(uid)),
                                       (processing.PHOTO, processing.IMAGE)]}
        self.assertEqual(set(metadata), set(objects))
        manifest = {key: (metadata[key], digest(value)) for key, value in objects.items()}

        storage = BytesIO()
        with ZipFile(storage, "w") as snapshot:
            for key, value in objects.items():
                snapshot.writestr(key, value)
        objects.clear()

        # A provider submission after the snapshot will be missing from the
        # restored database. Keep both ambiguous calls on hold.
        self.assertTrue(self.sql(transaction("written_profile_worker",
            f"private.campus_profile_guard('{after_backup}','send')")))
        self.assertEqual(self.sql(app(withdrawn, "revoke")), "revoked")
        self.erase(erased)
        self.sql(FENCE)
        self.assert_stopped(blocked)
        # Stand in for independent incident evidence by capturing the synthetic
        # ledger AFTER fencing and BEFORE rolling back the database.
        ledger = self.sql("""select json_object_agg(user_id, json_build_array(import_id,submitted))
                          as v from private.campus_profile_consent""")
        self.assertEqual(ledger[late[0]], [late[1], 1])
        self.assertEqual(ledger[retry[0]], [retry[1], 0])
        for ticket in (safe, paid, stopped, removed, after_backup):
            self.stale(ticket)
        self.assertEqual(self.sql(processing.review(done, blocked)), ["complete", True, True])

        self.assertFalse(self.sql(FENCE, action="restore", checksum="0"*64))
        self.assertTrue(self.sql(FENCE, action="restore", checksum=backup))
        self.assert_stopped(blocked)
        self.assertEqual(self.inventory(), metadata)
        self.assertEqual(self.sql(app(withdrawn, "status")), "denied")
        # Closing a gate does not erase outstanding leases. Advance this
        # fixture's 15-minute lease deadline, then confirm the drain.
        self.assertEqual(self.sql("select count(*) as v from private.origin_art where leased_until>now()"), 1)
        self.sql("update private.origin_art set leased_until=now()-interval '1 second'")
        self.assertEqual(self.sql("select count(*) as v from private.origin_art where leased_until>now()"), 0)
        # Simulated independent deletion and withdrawal log. Replay twice to
        # prove idempotency while all jobs, tickets and route access are closed.
        for _ in range(2):
            self.assertEqual(self.sql(app(withdrawn, "revoke")), "revoked")
            self.erase(erased)
        self.assertEqual(self.sql(app(withdrawn, "status")), "revoked")
        self.assertEqual(self.sql(f"""select submitted as v from private.campus_profile_consent
                                where user_id='{UUID(late[0])}'"""), 0)
        allowed = {x[0] for x in (done, retry, uncertain, blocked, late)}
        with ZipFile(storage) as snapshot:
            self.assertEqual(sorted(snapshot.namelist()), sorted(manifest))
            restored = {key: snapshot.read(key) for key in snapshot.namelist() if metadata[key][0] in allowed}
        self.assertEqual(len(restored), 10)
        for key in restored:
            self.assertFalse(key.startswith((erased[0], withdrawn[0])))

        def verify(candidate):
            rows = self.inventory()
            expected = {key for key, row in metadata.items() if row[0] in allowed}
            return set(candidate) == expected and all(
                (rows.get(key), digest(raw)) == manifest[key] and len(raw) == metadata[key][2]
                for key, raw in candidate.items())

        photo = f"{retry[0]}/{processing.PHOTO}"
        self.assertFalse(verify({key: value for key, value in restored.items() if key != photo}))
        self.assertFalse(verify({**restored, photo: bytes(len(restored[photo]))}))
        self.assertFalse(verify({**restored, f"{erased[0]}/{processing.PHOTO}": processing.IMAGE}))
        self.assertTrue(verify(restored))

        # One launch for an explicitly reviewed pre-send grant. There must be
        # positive evidence of no submission, including after the backup.
        def safe_to_resume(account, evidence):
            uid, batch = account
            return uid in allowed and evidence.get(uid) == [batch, 0]

        self.assertFalse(safe_to_resume(retry, {}))
        self.assertFalse(safe_to_resume(retry, {retry[0]: [str(uuid4()), 0]}))
        pending = (retry, uncertain, withdrawn, erased, late)
        self.assertEqual([a for a in pending if safe_to_resume(a, ledger)], [retry])
        self.sql(f"""begin;
            update private.campus_profile_dispatch set enabled_until=now()+interval '10 minutes',
                remaining=1,last_tick=null,last_signal=null;
            update private.campus_profile_routes set paused=false where user_id='{UUID(retry[0])}';
            update private.campus_profile_runs r set state='queued' from private.campus_profile_consent c
             where (r.user_id,r.import_id)=(c.user_id,c.import_id) and r.user_id='{UUID(retry[0])}'
               and r.state='held' and r.calls=0 and c.submitted=0 and c.attempts<3
               and private.campus_profile_eligible(r);
            commit;""")
        for ticket in (safe, paid, stopped, removed, after_backup):
            self.stale(ticket)
        self.assertFalse(self.sql(transaction("origin_worker",
                             f"private.origin_ticket_current('{self.city}')")))
        self.assertEqual(self.sql(processing.request(retry)), "queued")
        self.assertEqual(self.sql(processing.request(uncertain)), "denied")
        self.assertEqual(self.sql(processing.request(late)), "denied")
        self.assertEqual(self.sql(f"""select state as v from private.campus_profile_runs
                                where user_id='{UUID(late[0])}'"""), "held")
        self.signal()
        with patch.object(processing, "SampleArchive",
                          lambda *args: RestoredArchive(*args, restored)):
            self.assertEqual(processing.process(self.sql)[0], retry[0])
        self.assertIsNone(self.sql(TAKE))
        self.assertEqual(self.sql(processing.request(retry)), "complete")
        self.assertEqual(self.sql(processing.review(retry, done)), ["complete", True, True])
        self.assertEqual(self.sql(processing.review(done, retry)), ["complete", True, True])
        self.assertEqual(self.sql(f"""select json_build_array(r.state,r.calls,c.submitted,c.attempts)
            as v from private.campus_profile_runs r join private.campus_profile_consent c using(user_id,import_id)
            where r.user_id='{UUID(uncertain[0])}'"""), ["held", 1, 1, 1])
        self.assertEqual(self.sql("select count(*) as v from private.personality_claim_reports"), 2)
        self.assertEqual(self.sql("""select json_build_array(jobs_left,calls_left,
                (select remaining from private.campus_profile_dispatch)) as v
            from private.campus_profile_budget"""), [0, 0, 0])
        self.sql(FENCE)
        self.assert_stopped(blocked)
