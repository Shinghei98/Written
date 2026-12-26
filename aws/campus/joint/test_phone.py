"""No AWS or Supabase access. Test the tagged SQL, actual profile worker and task bindings."""
import ast
from base64 import b64decode
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from subprocess import PIPE, Popen
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4
import zlib

from aws.campus.joint import phone, routed, test_database as joint, test_infrastructure as infra
from aws.campus.profile.replay import pgcmd

WINDOW = phone.PhoneWindow(infra.TAG)
NS = WINDOW.schema


class Templates(TestCase):
    def test_replay_only(self):
        for tag in ("AABBCCDD", "abcd123", "abcdef007", "ff1212;_", None):
            with self.assertRaises(ValueError):
                phone.PhoneWindow(tag)
        with self.assertRaises(ValueError):
            phone.PhoneWindow(infra.TAG, project="pilot")
        with self.assertRaises(ValueError):
            WINDOW.build(uuid4(), uuid4(), photo=b"\xff\xd8")
        with self.assertRaises(ValueError):
            WINDOW.build(uuid4(), uuid4(), art_live="false")
        with self.assertRaises(ValueError):
            WINDOW.build(uuid4(), uuid4(), hometown_enabled="false")
        self.assertIn(f"revoke execute on function public.{NS}_save_memory_hometown(text,text) from authenticated;",
                      WINDOW.build(uuid4(), uuid4(), hometown_enabled=False))
        self.assertIn("'art_live',true", WINDOW.build(uuid4(), uuid4(), art_live=True))
        sql = WINDOW.build(uuid4(), uuid4())
        self.assertNotRegex(sql, rf"\b(?:api|private|public(?!\.{NS}_))\.")
        for operation in ("admission", "profile_request", "profile_review", "pet_sticker",
                          "save_memory_hometown", "personality_origin_art"):
            self.assertIn(f"function public.{NS}_{operation}(", sql)
        self.assertIn(phone.PHOTO_SHA256, sql)
        self.assertIn(f"/rpc/{NS}_profile_archive_path", WINDOW.broker())
        for rendered in (sql, WINDOW.storage_policies(uuid4()), WINDOW.broker(), WINDOW.close(), WINDOW.samples()):
            self.assertNotRegex(rendered, "written_joint_|written_unified|written_profile_replay")

    def test_no_paid_access_by_default_and_rebound_embedded_modules(self):
        def task(lane, **kwargs):
            return WINDOW.task(infra.ACCOUNT, infra.VPC, lane, infra.SECRETS, **kwargs)

        with self.assertRaises(ValueError):
            task("client")
        with self.assertRaises(ValueError):
            task("profile", live=True)
        for lane in ("profile", "pet", "origin"):
            doc = task(lane)
            rendered = json.dumps(doc)
            self.assertNotRegex(rendered, "written_joint_|written_unified|bedrock:Invoke")
            for key in ("pet_artist", "origin_artist", "client"):
                self.assertNotIn(infra.SECRETS[key], rendered)
            job = doc["Resources"]["Task" if lane == "profile" else "Job"]
            container, = job["Properties"]["ContainerDefinitions"]
            source, = container["Command"]
            if lane == "profile":
                self.assertIn(NS + "_profile_job", source)
                self.assertIn("/functions/v1/" + WINDOW.broker_name, source)
                continue
            launch = ast.parse(source).body[-1].value
            self.assertEqual([ast.literal_eval(a) for a in launch.args[2:]], [lane, False, False, False])
            raw = b""
            for digest, encoded in ast.literal_eval(launch.args[0]).values():
                module = zlib.decompress(b64decode(encoded, validate=True))
                self.assertEqual(sha256(module).hexdigest(), digest)
                raw += module
            self.assertNotIn(b"written_unified", raw)
            self.assertIn(f"{NS}.lease_{lane}_art".encode(), raw)
            self.assertIn(infra.SECRETS[lane + "_artist"], json.dumps(task(lane, live=True)))

    def test_dispatchers_start_disabled_and_do_not_share_task_counts(self):
        role = f"arn:aws:iam::{infra.ACCOUNT}:role/"
        ecs = f"arn:aws:ecs:us-east-1:{infra.ACCOUNT}:"
        tasks = {k: dict(Job=ecs+"task-definition/"+k+":9", Pull=role+k) for k in ("pet", "origin")}
        tasks["profile"] = dict(Task=ecs+"task-definition/profile:1", ExecutionRole=role+"pull", TaskRole=role+"role")
        for lane, route in (("art", "sticker"), ("profile", "profile")):
            doc = WINDOW.launcher(infra.ACCOUNT, ecs+"cluster/staging", "sg-"+"a"*17,
                                  ["subnet-"+c*17 for c in "ab"], tasks, lane, infra.SECRETS)
            self.assertEqual(doc["Resources"]["Heartbeat"]["Properties"]["State"], "DISABLED")
            src = doc["Resources"]["Tick"]["Properties"]["Code"]["ZipFile"]
            self.assertIn(f"/rpc/{NS}_{route}_dispatch", src)
            self.assertIn("written-phone-"+infra.TAG+"-", src)
            self.assertNotIn("written-joint-", src)


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == joint.contract.US,
            "requires local PGlite and isolated US worker mode")
class Database(TestCase):
    sql = joint.contract.ProfileFixture.__dict__["sql"]
    close = joint.contract.ProfileFixture.__dict__["close"]
    execute = joint.Pipeline.execute
    scoped = joint.Pipeline.scoped

    def setUp(self):
        self.install()

    def install(self, *, campus=False):
        self.owner, self.other, self.batch = [str(uuid4()) for _ in range(3)]
        cls = type(self)
        node = joint.contract.NODE.replace("written_profile_worker", NS + "_worker")
        cls.node = Popen(["node", "--input-type=module", "-e", node, os.environ["WRITTEN_PGLITE"]],
                         stdin=PIPE, stdout=PIPE, text=True)
        self.addCleanup(cls.close)
        setup = pgcmd.test_fixture.bootstrap_sql()
        self.sql(setup[:setup.index("create view public.users")] +
                 setup[setup.index("create table storage.objects"):setup.index("create table private.personality_claim_reports")])
        self.sql(f"""
            create table auth.sessions(user_id uuid);
            alter table auth.users add column raw_app_meta_data jsonb, add column email_confirmed_at timestamptz;
            insert into auth.users(id,email,email_confirmed_at,raw_app_meta_data) values
                ('{self.owner}','joint-owner@example.com',now(),'{{"written_test":"profile-v1"}}'),
                ('{self.other}','joint-other@example.com',now(),'{{"written_test":"profile-v1"}}');
            grant usage on schema storage to authenticated;
            grant insert, select, delete on storage.objects to authenticated;
            alter table storage.objects enable row level security;
            create schema written_unified;
            create role written_joint_worker;
        """)
        if campus:
            self.broker = str(uuid4())
            self.sql(f"""insert into auth.users(id,email,email_confirmed_at,raw_app_meta_data) values
                  ('{self.broker}','joint-{WINDOW.tag}-broker@example.com',now(),'{{"written_test":"profile-v1"}}');""")
            self.sql(routed.setup(WINDOW, self.owner, self.batch, self.broker))
        else:
            self.sql(WINDOW.build(self.owner, self.batch))
            self.sql(WINDOW.storage_policies(self.owner))
        for lane in ("profile", "pet", "origin"):
            self.sql(f"create role {NS}_{lane}_job nologin;")
        self.contents = {pgcmd.PHOTO: phone.client.photo(), "internal-import.json": phone.client.marker(self.owner)}

    def rpc_rows(self, name, *args, uid=None):
        placeholders = ",".join("$"+str(i+1) for i in range(len(args)))
        return self.scoped("authenticated", f"select * from public.{NS}_{name}({placeholders})",
                           args, uid=uid or self.owner)

    def rpc(self, name, *args, uid=None):
        rows = self.rpc_rows(name, *args, uid=uid)
        if rows:
            row, = rows
            value, = row.values()
            return value

    def upload(self, name, uid=None):
        self.scoped("authenticated", """insert into storage.objects(bucket_id,name,owner_id,version,metadata)
          values ('library-photos',$1,$2,'1',jsonb_build_object('size',$3::integer))""",
            [self.owner+"/"+name, self.owner, len(self.contents.get(name, b""))], uid=uid or self.owner)

    def test_admission_tracks_the_actual_city_grant(self):
        self.sql(f"revoke execute on function public.{NS}_save_memory_hometown(text,text) from authenticated")
        self.assertIs(self.rpc("admission")["hometown_enabled"], False)
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            self.rpc("save_memory_hometown", "St. Louis", "US")
        self.assertIsNone(self.rpc("admission", uid=self.other))

    def test_admission_and_storage_expire_together(self):
        grant = self.rpc("admission")
        deadline = datetime.fromisoformat(grant.pop("deadline"))
        self.assertEqual(deadline.utcoffset(), timedelta(0))
        self.assertIs(grant.pop("requested"), False)
        self.assertEqual(grant, dict(owner=self.owner, import_id=self.batch, art_live=False, hometown_enabled=True))
        self.assertIsNone(self.rpc("admission", uid=self.other))
        for role in ("anon", "service_role"):
            with self.assertRaisesRegex(RuntimeError, "permission denied"):
                self.scoped(role, f"select public.{NS}_admission()", uid=self.owner)
        for change in ("email='test@example.com'", "raw_app_meta_data='{}'", "email_confirmed_at=null"):
            self.sql(f"begin; update auth.users set {change} where id='{self.owner}';")
            self.assertIsNone(self.rpc("admission"))
            self.sql("rollback;")
        self.assertFalse(self.rpc("profile_request", str(uuid4())))
        with self.assertRaisesRegex(RuntimeError, "row-level security"):
            self.upload("unapproved.jpg")
        with self.assertRaisesRegex(RuntimeError, "row-level security"):
            self.upload(pgcmd.PHOTO, uid=self.other)
        self.upload(pgcmd.PHOTO)
        read = "select name from storage.objects"
        self.assertEqual(self.scoped("authenticated", read, uid=self.other), [])
        self.assertEqual(len(self.scoped("authenticated", read, uid=self.owner)), 1)
        self.sql(f"update {NS}.admission set deadline=now();")
        self.assertIsNone(self.rpc("admission"))
        self.assertFalse(self.rpc("profile_request", self.batch))
        self.assertEqual(self.scoped("authenticated", read, uid=self.owner), [])
        with self.assertRaisesRegex(RuntimeError, "row-level security"):
            self.upload("internal-import.json")

    def finished_fixture(self):
        self.assertEqual(self.rpc_rows("personality_story_status", self.batch), [])
        for name in self.contents:
            self.upload(name)
        self.assertFalse(self.rpc("profile_request", self.batch, uid=self.other))
        self.assertIs(self.rpc("admission")["requested"], False)
        self.assertTrue(self.rpc("profile_request", self.batch))
        self.assertIs(self.rpc("admission")["requested"], True)
        queued, = self.rpc_rows("personality_story_status", self.batch)
        self.assertEqual((queued["import_id"], queued["provider"], queued["phase"], queued["completed"]),
                         (self.batch, "chatgpt", 1, False))
        self.assertEqual(self.rpc_rows("personality_story_status", self.batch, uid=self.other), [])
        self.assertEqual(self.rpc_rows("personality_story_status", str(uuid4())), [])
        self.assertIsNone(self.rpc("memory_hometown"))

        def read(name, *, version):
            ticket = self.sql(f"select ticket from {NS}.campus_profile_runs")[0]["ticket"]
            broker = getattr(self, "broker", None)
            obj = self.scoped("authenticated" if broker else "service_role",
                              f"select public.{NS}_profile_archive_path($1,$2) as obj",
                              [ticket, name], uid=broker)[0]["obj"]
            if broker:
                self.assertEqual(len(self.scoped("authenticated","select name from storage.objects",uid=broker)),2)
                self.assertIsNone(self.rpc("profile_archive_path",ticket,name,uid=self.other))
            self.assertEqual(obj, dict(path=self.owner+"/"+name, version=version, bytes=len(self.contents[name])))
            return self.contents[name]

        store = joint.profile_store.Store(self, pipeline=joint.contract.US)
        store._schema = NS
        archive = Mock()
        archive.read.side_effect = read
        with patch("socket.socket.connect", side_effect=AssertionError("live network")), \
             patch.object(joint.job.job.prep.shutil, "which", return_value=None):
            result = joint.contract.worker.run_once(store, lambda owner, ticket: archive, check=lambda **kw: None,
                provider_factory=lambda verify: joint.contract.BedrockProvider(verify=verify, send=joint.profile_replay.send))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(self.rpc_rows("personality_story_status", self.batch),
                         [dict(queued, phase=4, completed=True)])
        review = self.rpc("profile_review", self.batch)
        self.assertTrue(review["ready"])
        self.assertIs(self.rpc("admission")["requested"], True)
        self.assertIn("playing chess", str(review["items"]))
        self.assertFalse(self.rpc("profile_review", self.batch, uid=self.other)["ready"])
        self.assertTrue(self.rpc("profile_request", self.batch))
        self.assertEqual(self.rpc("profile_review", self.batch), review)
        self.sql(f"insert into {NS}.pet_art_service(until_at) values(now()+interval '10 minutes')")
        scope = self.rpc("pet_sticker", self.batch)["scope"]
        self.assertEqual(self.rpc("save_memory_hometown", "St. Louis", "US")["source"], "user")
        self.assertEqual(self.rpc("memory_hometown"), dict(city="St. Louis", country="US", source="user", countries=["US"]))
        self.assertIsNone(self.rpc("memory_hometown", uid=self.other))
        self.assertEqual(self.rpc("personality_origin_art", self.batch)["originCity"], "St. Louis")
        self.assertEqual(self.rpc("pet_sticker", self.batch, "request_v1", scope)["state"], "pending")
        self.assertEqual(self.rpc("pet_sticker", self.batch, "remove", scope)["state"], "removed")
        self.assertEqual(self.rpc("save_memory_hometown", None, None)["source"], "cleared")
        self.assertEqual(self.rpc("memory_hometown"), dict(city=None, country=None, source="cleared", countries=["US"]))

    def test_scoped_release_evidence_and_receipted_edits(self):
        self.finished_fixture()

        def claim():
            row, = self.rpc("profile_review", self.batch)["items"]
            return row

        original = claim()
        key = (self.batch, original["id"], original["receipt"])
        evidence, edit = "personality_claim_evidence", "edit_personality_claim"
        self.assertEqual(len(self.rpc(evidence, *key)["evidence"]), original["evidence_count"])
        self.assertGreater(original["evidence_count"], 0)
        for batch, item, receipt, owner in (
            (*key, self.other), (str(uuid4()), *key[1:], self.owner),
            (self.batch, "K"+"0"*32, key[2], self.owner), (*key[:2], "0"*64, self.owner),
        ):
            self.assertIsNone(self.rpc(evidence, batch, item, receipt, uid=owner))
            self.assertFalse(self.rpc(edit, batch, item, receipt, "yes", "", str(uuid4()), uid=owner))
        for op, value in (("add", "{}"), ("correct", "sample"), ("yes", "sample"), ("unknown", "")):
            self.assertFalse(self.rpc(edit, *key, op, value, str(uuid4())))
        self.assertEqual(claim(), original)
        for op in ("yes", "no", "neutral", "hide", "restore", "reset"):
            current = claim()
            args = (self.batch, current["id"], current["receipt"], op, "", str(uuid4()))
            self.assertTrue(self.rpc(edit, *args))
            self.assertTrue(self.rpc(edit, *args))
            self.assertFalse(self.rpc(edit, *key, "hide" if op != "hide" else "yes", "", args[-1]))
            updated = claim()
            self.assertEqual(updated["hidden"], op == "hide")
            if op in ("yes", "no", "neutral"):
                self.assertEqual(updated["answer"], op)
        self.assertIsNone(claim()["answer"])
        self.sql(f"update {NS}.admission set deadline=now()")
        self.assertEqual(self.rpc_rows("personality_story_status", self.batch), [])
        self.assertIsNone(self.rpc("memory_hometown"))
        self.assertIsNone(self.rpc(evidence, *key))
        self.assertFalse(self.rpc(edit, *key, "yes", "", str(uuid4())))

    def test_profile_publication_art_opt_in_and_guarded_close(self):
        self.finished_fixture()
        retire = f"""begin; set local written.test_owner='{self.owner}';
            set local written.test_other='{self.other}'; {WINDOW.close()} commit;"""
        with self.assertRaisesRegex(RuntimeError, "unexpected staging state"):
            self.sql(retire)
        self.assertEqual(len(self.scoped("authenticated", "delete from storage.objects returning name", uid=self.owner)), 2)
        self.sql(retire)
        self.assertEqual(self.sql("select * from auth.users"), [])
        self.assertEqual(self.sql("select * from pg_policies where schemaname='storage'"), [])
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            self.rpc("admission")
        for fn in phone.APP_SIGNATURES:
            self.assertEqual(self.sql(f"""select has_function_privilege('authenticated',
                'public.{NS}_{fn}', 'execute') as allowed"""), [dict(allowed=False)])

    def test_retirement_is_atomic_and_keeps_other_namespaces(self):
        self.finished_fixture()
        self.sql(WINDOW.samples())
        self.scoped("authenticated", "delete from storage.objects", uid=self.owner)
        self.sql(f"""create schema {NS}_extra;
            create view {NS}_extra.keep as select * from {NS}.admission;
            create function public.{NS}_extra_admission() returns integer language sql as $$select 1$$;
            create role {NS}_extra_worker;
            grant {NS}_worker to {NS}_profile_job;
            grant {NS}_pet to {NS}_pet_job;
            grant {NS}_origin to {NS}_origin_job;""")
        retire = f"""begin; set local written.test_owner='{self.owner}';
            set local written.test_other='{self.other}'; {WINDOW.retire()} commit;"""
        with self.assertRaisesRegex(RuntimeError, "depend"):
            self.sql(retire)
        self.assertTrue(self.rpc("admission")["requested"])
        self.sql(f"drop view {NS}_extra.keep")
        self.sql(retire)
        self.assertEqual(self.sql("select * from auth.users"), [])
        self.assertEqual(self.sql("select * from pg_policies where schemaname='storage'"), [])
        for catalog, name, keep in (("pg_namespace", "nspname", "_extra"), ("pg_roles", "rolname", "_extra_worker"),
                                    ("pg_proc", "proname", "_extra_admission")):
            self.assertEqual(self.sql(f"select {name} as name from {catalog} where starts_with({name},'{NS}')"),
                             [dict(name=NS + keep)])
        self.assertEqual(self.sql("select 1 as ok from pg_namespace where nspname='written_unified'"), [dict(ok=1)])
        self.assertEqual(self.sql("select 1 as ok from pg_roles where rolname='written_joint_worker'"), [dict(ok=1)])


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE")==joint.contract.US,
            "requires local PGlite and isolated US worker mode")
class Routed(TestCase):
    sql = Database.__dict__["sql"]
    close = Database.__dict__["close"]
    execute = Database.execute
    scoped = Database.scoped
    rpc = Database.rpc
    rpc_rows = Database.rpc_rows
    upload = Database.upload

    def test_signed_in_cloud_grant_broker_and_teardown(self):
        Database.install(self, campus=True)
        token = joint.dispatch.configure(self.sql, NS, joint.contract.US)
        self.assertFalse(self.scoped("anon", f"select public.{NS}_profile_dispatch($1) as due", [token])[0]["due"])
        Database.finished_fixture(self)
        self.assertTrue(self.rpc("profile_request",self.batch))
        self.assertEqual(self.sql(f"select attempts,submitted,reserved_calls from {NS}.campus_profile_consent"),
                         [dict(attempts=1,submitted=2,reserved_calls=3)])
        self.assertEqual(self.scoped("authenticated","select name from storage.objects",uid=self.broker),[])
        self.scoped("authenticated","delete from storage.objects", uid=self.owner)
        self.sql(f"""begin; set local written.test_owner='{self.owner}';
            set local written.test_other='{self.other}'; {routed.retire(WINDOW,self.broker)} commit;""")
        self.assertEqual(self.sql("select * from auth.users"), [])
        self.assertEqual(self.sql("select * from pg_policies where schemaname='storage'"), [])
