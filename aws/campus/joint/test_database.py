"""Exercise the signed-in synthetic path in a new in-memory PostgreSQL database."""
from io import BytesIO
import os
from subprocess import PIPE, Popen
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image

from aws.campus.joint import database
from aws.campus.profile.replay import pgcmd
import profile_replay
import profile_store
import test_dispatch_sql as dispatch
import test_profile_contract as contract
import test_profile_job as job


def png(width, height):
    data = BytesIO()
    Image.new("RGBA", (width, height), "orange").save(data, format="PNG")
    return data.getvalue().hex()


class Binding(TestCase):
    def test_scope(self):
        with self.assertRaises(ValueError):
            database.build(uuid4(), uuid4(), None)
        with self.assertRaises(ValueError):
            database.build(uuid4(), uuid4(), b"\xff\xd8", project="pilot")
        sql = database.build(uuid4(), uuid4(), b"\xff\xd8")
        self.assertNotRegex(sql, r"\b(?:api|private|public(?!\.written_joint_))\.")
        self.assertNotIn("written_profile_replay", sql)
        self.assertNotIn("written_test_profile_", sql)
        self.assertIn("/rpc/written_joint_profile_archive_path", database.broker())
        self.assertEqual(database.storage_policies(uuid4()).count("written_joint_rehearsal_"), 3)


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE")==contract.US,
            "requires local PGlite and isolated US worker mode")
class Pipeline(TestCase):
    sql = contract.ProfileFixture.__dict__["sql"]
    close = contract.ProfileFixture.__dict__["close"]

    def execute(self, query, args):
        return contract.ProfileFixture.execute(self, query, args)

    def scoped(self, role, query, args=None, *, uid=None):
        try:
            self.sql(f"set role {role}")
            if uid:
                self.sql("select set_config('request.jwt.claim.sub',$1,false)", [uid])
            return self.sql(query, args)
        finally:
            self.sql("reset role")

    def rpc(self, name, *args, uid=None):
        placeholders = ",".join("$"+str(n+1) for n in range(len(args)))
        rows = self.scoped("authenticated", f"select * from public.written_joint_{name}({placeholders})",
                           args, uid=uid or self.owner)
        if rows:
            row, = rows
            value, = row.values()
            return value

    def signal(self, lane="sticker"):
        return self.scoped("anon", f"select public.written_joint_{lane}_dispatch($1) as due",
                           [self.tokens[lane]])[0]["due"]

    def setUp(self):
        self.owner, self.other, self.batch = [str(uuid4()) for _ in range(3)]
        cls = type(self)
        node = contract.NODE.replace("written_profile_worker", "written_joint_worker")
        cls.node = Popen(["node", "--input-type=module", "-e", node, os.environ["WRITTEN_PGLITE"]],
                         stdin=PIPE, stdout=PIPE, text=True)
        self.addCleanup(cls.close)
        setup = pgcmd.test_fixture.bootstrap_sql()
        self.sql(setup[:setup.index("create view public.users")] +
                 setup[setup.index("create table storage.objects"):setup.index("create table private.personality_claim_reports")])
        self.sql(f"""alter table auth.users add column raw_app_meta_data jsonb,
                         add column email_confirmed_at timestamptz;
            insert into auth.users(id,email,email_confirmed_at,raw_app_meta_data) values
                ('{self.owner}','test@example.com',now(),'{{"written_test":"profile-v1"}}'),
                ('{self.other}','other@example.com',now(),'{{"written_test":"profile-v1"}}');""")
        photo = job.snapshot(1)[1].contents[pgcmd.PHOTO]
        self.sql(database.build(self.owner, self.batch, photo))
        self.sql(database.storage_policies(self.owner))
        self.tokens = dict(profile=dispatch.configure(self.sql, database.SCHEMA, contract.US),
                           sticker=uuid4().hex + uuid4().hex)
        self.sql("""insert into written_unified.sticker_dispatch_config(token_sha,enabled_until,pet_checked_until)
            values(sha256(convert_to($1,'UTF8')),now()+interval '1 hour',now()+interval '1 hour')""",
            [self.tokens['sticker']])
        self.contents = {"internal-import.json":pgcmd.consent_bytes(self.owner), pgcmd.PHOTO:photo}
        for name, data in self.contents.items():
            self.sql(f"""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                values ('library-photos','{self.owner}/{name}','{self.owner}','1',
                        jsonb_build_object('size',{len(data)}));""")

    def publish(self):
        self.assertFalse(self.signal("profile"))
        self.assertFalse(self.rpc("profile_request",self.batch,uid=self.other))
        self.assertTrue(self.rpc("profile_request",self.batch))
        self.assertTrue(self.signal("profile"))
        self.assertEqual(self.signal(), dict(pet=False,origin=False))
        self.assertIsNone(self.rpc("save_memory_hometown", "St. Louis", "US"))
        self.assertIsNone(self.rpc("pet_sticker", self.batch))
        self.assertFalse(self.rpc("profile_review", self.batch)["ready"])

        def read(name, *, version):
            ticket = self.sql("select ticket from written_unified.campus_profile_runs")[0]["ticket"]
            query = "select public.written_joint_profile_archive_path($1,$2) as obj"
            obj = self.scoped("service_role", query, [ticket, name])[0]["obj"]
            self.assertEqual(obj, dict(path=self.owner+"/"+name, version=version, bytes=len(self.contents[name])))
            return self.contents[name]

        store = profile_store.Store(self, pipeline=contract.US)
        store._schema = database.SCHEMA
        archive = Mock()
        archive.read.side_effect = read
        sent = Mock(side_effect=profile_replay.send)
        with patch("socket.socket.connect", side_effect=AssertionError("live network")), \
             patch.object(job.job.prep.shutil, "which", return_value=None):
            result = contract.worker.run_once(store, lambda owner, ticket: archive, check=lambda **kw: None,
                provider_factory=lambda verify: contract.BedrockProvider(verify=verify, send=sent))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(sent.call_count, 2)
        review = self.rpc("profile_review", self.batch)
        self.assertTrue(review["ready"])
        self.assertIn("playing chess", str(review["items"]))
        self.assertTrue(review["items"][0]["receipt"])
        self.assertIsNone(self.rpc("pet_sticker", self.batch,uid=self.other))
        self.assertIsNone(self.rpc("save_memory_hometown", "St. Louis","US",uid=self.other))
        self.assertEqual(self.signal(),dict(pet=False,origin=False))
        state = self.rpc("pet_sticker", self.batch)
        self.assertEqual(state["state"], "available")
        self.scope = state["scope"]
        self.assertEqual(self.rpc("save_memory_hometown","St. Louis","US")["source"],"user")
        self.assertEqual(self.signal(),dict(pet=False,origin=True))
        self.assertIsNone(self.rpc("pet_sticker", self.batch, "request_v1","wrong"))
        self.assertEqual(self.rpc("pet_sticker",self.batch,"request_v1",self.scope)["state"],"pending")
        self.assertEqual(self.signal(),dict(pet=True,origin=True))

    def lease(self, lane):
        return self.scoped("written_joint_"+lane, f"select * from written_unified.lease_{lane}_art()")

    def test_receipt_and_both_queues(self):
        self.publish()
        pet, = self.lease("pet")
        city, = self.lease("origin")
        self.assertEqual(city["city"],"St. Louis")
        self.assertIn("Corgi",pet["profiles"][0]["detail"])
        self.assertEqual(self.lease("origin") + self.lease("pet"),[])
        self.assertEqual(self.signal(),dict(pet=False,origin=False))
        for lane, ticket, label, args in [("origin",city["ticket"],"Gateway Arch",(384,576)),
                                          ("pet",pet["ticket"],"description",(512,512))]:
            q = f"select written_unified.finish_{lane}_art($1,$2,decode($3,'hex')) as ok"
            for first in (True, False):
                self.assertEqual(self.scoped("written_joint_"+lane,q,[ticket,label,png(*args)]),[dict(ok=first)])
            self.assertIsNone(self.rpc("personality_origin_art",self.batch,uid=self.other))
            self.assertIsNone(self.rpc("pet_sticker",self.batch,uid=self.other))
        self.assertEqual(self.rpc("pet_sticker",self.batch)["basis"],"description")
        city = self.rpc("personality_origin_art",self.batch)
        self.assertTrue(city["originArt"])
        self.assertEqual(self.rpc("profile_review",self.batch)["originArt"], city["originArt"])
        self.assertTrue(self.rpc("profile_request",self.batch))
        self.assertFalse(self.signal("profile"))
        self.assertEqual(self.signal(),dict(pet=False,origin=False))
        self.assertEqual(self.rpc("pet_sticker",self.batch,"remove",self.scope)["state"],"removed")
        self.assertEqual(self.rpc("save_memory_hometown",None,None)["source"],"cleared")
        self.assertIsNone(self.rpc("personality_origin_art",self.batch))

    def test_failed_or_expired_art_does_not_earn_another_lease(self):
        self.publish()
        pet, = self.lease("pet")
        city, = self.lease("origin")
        self.assertEqual(self.scoped("written_joint_pet",
            "select written_unified.finish_pet_art($1,'retry',null) as recorded", [pet["ticket"]]),
            [dict(recorded=True)])
        self.assertEqual(self.scoped("written_joint_origin",
            "select written_unified.fail_origin_art($1) as recorded", [city["ticket"]]),
            [dict(recorded=True)])
        self.sql("""update written_unified.origin_art set retry_at=now()-interval '1 hour';
                    update written_unified.pet_art set due_at=now()-interval '1 hour';""")
        self.assertEqual(self.signal(), dict(pet=False,origin=False))
        self.assertFalse(self.lease("origin") + self.lease("pet"))
        self.assertEqual(self.rpc("pet_sticker",self.batch)["state"],"failed")
        self.assertEqual(self.sql("select count(*)::int as n from written_unified.art_attempts"),[dict(n=2)])

    def test_split_grants(self):
        for role in ("written_joint_worker","written_joint_pet","written_joint_origin"):
            for table in ("origin_art","pet_art","personality_claim_reports","art_attempts"):
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.scoped(role, f"select * from written_unified.{table}")
            for lane in ("pet","origin"):
                if role != "written_joint_"+lane:
                    with self.assertRaisesRegex(RuntimeError, "permission denied"):
                        self.scoped(role, f"select * from written_unified.lease_{lane}_art()")
        for role in ("anon","authenticated"):
            with self.assertRaisesRegex(RuntimeError, "permission denied"):
                self.scoped(role, "select public.written_joint_profile_archive_path($1,'internal-import.json')",
                            [self.batch], uid=self.owner)
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            self.scoped("anon","select public.written_joint_pet_sticker($1)",[self.batch])
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            self.scoped("authenticated","select public.written_joint_sticker_dispatch($1)",
                        [self.tokens["sticker"]],uid=self.owner)
        with self.assertRaisesRegex(RuntimeError, "Dispatch denied"):
            self.scoped("anon","select public.written_joint_sticker_dispatch($1)",[self.tokens["profile"]])
