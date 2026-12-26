"""Only an in-memory PGlite instance and synthetic provider replies."""
import os
from subprocess import PIPE, Popen
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from aws.campus.profile.replay import pgcmd
import test_dispatch_sql as dispatch
import test_profile_contract as contract
import test_profile_job as job
import profile_store

PRIVATE = "written_profile_replay"


class SQL(TestCase):
    def test_replay_endpoint_and_storage_pins(self):
        entry = pgcmd.broker()
        self.assertIn(f'https://{pgcmd.PROJECT}.supabase.co', entry)
        self.assertIn('/rpc/written_test_profile_archive_path', entry)
        self.assertNotIn('/rpc/profile_archive_path', entry)
        with self.assertRaises(ValueError):
            pgcmd.broker(project="pilot")
        owner = uuid4()
        ddl = pgcmd.storage_policies(owner)
        self.assertEqual(ddl.count("create policy"), 3)
        self.assertEqual(ddl.count(f"auth.uid()='{owner}'"), 3)
        self.assertEqual(ddl.count(f"owner_id='{owner}'"), 2)
        self.assertEqual(ddl.count(f"{owner}/{pgcmd.PHOTO}"), 3)
        self.assertNotIn("for update", ddl)
        with self.assertRaises(ValueError):
            pgcmd.storage_policies(owner, project="pilot")

    def test_guard(self):
        with self.assertRaises(ValueError):
            pgcmd.build(uuid4(), uuid4(), project="pilot")
        with self.assertRaises(ValueError):
            pgcmd.build(uuid4(), uuid4(), b"fake")
        self.assertNotRegex(pgcmd.build(uuid4(), uuid4()),
                            r"\b(?:api|private|ontology|semantic_private|public(?!\.written_test_profile_))\.")


@skipUnless(os.getenv("WRITTEN_PGLITE"), "requires local PGlite")
class Replay(TestCase):
    sql = contract.ProfileFixture.__dict__["sql"]
    close = contract.ProfileFixture.__dict__["close"]

    def execute(self, query, args):
        return contract.ProfileFixture.execute(self, query.replace("private.", PRIVATE+"."), args)

    def rpc(self, fn, owner=None, batch=None):
        try:
            return self.sql(f"""
                set role authenticated;
                select set_config('request.jwt.claim.sub','{owner or self.owner}',false);
                select public.written_test_profile_{fn}('{batch or self.batch}') as result;
            """)[0]["result"]
        finally:
            self.sql("reset role")

    def install(self, photo):
        self.owner, self.batch = str(uuid4()), str(uuid4())
        cls = type(self)
        cls.node = Popen(["node", "--input-type=module", "-e", contract.NODE,
                         os.environ["WRITTEN_PGLITE"]], stdin=PIPE, stdout=PIPE, text=True)
        self.addCleanup(cls.close)
        setup = pgcmd.test_fixture.bootstrap_sql()
        self.sql(setup[:setup.index("create view public.users")] +
                 setup[setup.index("create table storage.objects"):setup.index("create table private.personality_claim_reports")])
        self.sql(f"""alter table auth.users add column raw_app_meta_data jsonb,
                         add column email_confirmed_at timestamptz;
            insert into auth.users(id,email,email_confirmed_at) values
                ('{self.owner}','test@example.com',now());
            create table private.personality_jobs (old_name int);
            create table public.distilled_records (old_name int);""")
        sql = pgcmd.build(self.owner, self.batch, photo)
        with self.assertRaisesRegex(RuntimeError,"verified synthetic"):
            self.sql(sql)
        self.sql("""update auth.users set raw_app_meta_data='{"written_test":"profile-v1"}';""")
        self.sql(sql)
        # Only the worker schema moves. The anonymous scheduler RPC retains its
        # deployed name, and must see no work before a signed-in request.
        self.sql((pgcmd.PROFILE/"dispatch.sql").read_text().replace("private.", PRIVATE+"."))
        self.token = dispatch.configure(self.sql, PRIVATE, contract.US)
        self.assertFalse(dispatch.signal(self.sql, self.token))
        self.assertFalse(self.rpc("request"))
        self.contents = {"internal-import.json":pgcmd.consent_bytes(self.owner)}
        if photo:
            self.contents[pgcmd.PHOTO] = photo
        for name, data in self.contents.items():
            self.sql(f"""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                values ('library-photos','{self.owner}/{name}','{self.owner}','1',
                        jsonb_build_object('size',{len(data)}));""")
        self.assertFalse(self.rpc("request", owner=uuid4()))
        self.assertFalse(self.rpc("request", batch=uuid4()))
        self.assertTrue(self.rpc("request"))
        self.assertTrue(self.rpc("request"))
        self.assertFalse(self.rpc("review")["ready"])
        self.store = profile_store.Store(self, pipeline=contract.US)
        self.assertIsNone(profile_store.Store(self).take())

    def test_no_photo(self):
        self.install(None)
        self.assertTrue(dispatch.signal(self.sql, self.token))
        self.assertFalse(dispatch.signal(self.sql, self.token))
        self.assertEqual(self.sql("""select
            has_function_privilege('anon','public.written_test_profile_request(uuid)','execute') as submit,
            has_function_privilege('anon','public.written_test_profile_review(uuid)','execute') as review,
            has_schema_privilege('authenticated','written_profile_replay_api','usage') as direct,
            has_function_privilege('written_profile_worker',
                'public.written_test_profile_archive_path(uuid,text)','execute') as broker,
            has_function_privilege('written_profile_worker',
                'written_profile_replay.profile_test_eligible(uuid)','execute') as helper
            """), [dict(submit=False, review=False, direct=False, broker=False, helper=False)])
        held = self.store.take()
        self.assertEqual(held["data"]["owner"], self.owner)
        with self.assertRaisesRegex(RuntimeError,"permission denied"):
            self.sql("select * from written_profile_replay.campus_profile_runs", limited=True)
        self.assertTrue(self.store.guard(held["ticket"], "send"))
        self.assertFalse(self.store.guard(held["ticket"], "send"))
        self.sql("update written_profile_replay.admission set deadline=now()")
        self.assertFalse(self.rpc("request"))

    def test_withdrawn_identity_never_leases(self):
        self.install(None)
        self.sql("update auth.users set raw_app_meta_data='{}'")
        self.assertFalse(self.rpc("request"))
        self.assertFalse(dispatch.signal(self.sql, self.token))
        self.assertIsNone(self.store.take())
        self.assertEqual(self.rpc("review"), dict(ready=False, items=[]))

    @skipUnless(os.getenv("WRITTEN_PROFILE_MODE")==contract.US, "use isolated US worker mode")
    def test_photo_review(self):
        self.install(job.snapshot(1)[1].contents[pgcmd.PHOTO])
        self.assertTrue(dispatch.signal(self.sql, self.token))
        archive = Mock()

        def read(name, *, version):
            ticket = self.sql("select ticket from written_profile_replay.campus_profile_runs")[0]["ticket"]
            query = f"select public.written_test_profile_archive_path('{ticket}','{name}') obj"
            try:
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.sql("set role authenticated;"+query)
                obj = self.sql("set role service_role;"+query)[0]["obj"]
                self.assertEqual(obj, dict(path=self.owner+"/"+name, version=version,
                                           bytes=len(self.contents[name])))
            finally:
                self.sql("reset role")
            return self.contents[name]

        archive.read.side_effect = read
        sent = Mock(side_effect=job.respond)
        with patch("socket.socket.connect", side_effect=AssertionError("live network")), \
             patch.object(job.job.prep.shutil, "which", return_value=None):
            result = contract.worker.run_once(self.store, lambda owner, ticket: archive, check=lambda **kw: None,
                provider_factory=lambda verify: contract.BedrockProvider(verify=verify, send=sent))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(sent.call_count, 2)
        self.assertTrue(self.rpc("request"))
        self.sql("update written_profile_replay.campus_profile_dispatch set last_signal=null")
        self.assertFalse(dispatch.signal(self.sql, self.token))
        self.assertIsNone(self.store.take())
        review = self.rpc("review")
        self.assertTrue(review["ready"])
        self.assertIn("playing chess",str(review["items"]))
        self.assertEqual(self.rpc("review", owner=uuid4()), dict(ready=False, items=[]))
        self.assertEqual(self.rpc("review", batch=uuid4()), dict(ready=False, items=[]))
