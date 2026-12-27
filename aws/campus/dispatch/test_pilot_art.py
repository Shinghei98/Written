"""Pilot-only queue isolation and disabled worker checks through 0550 in PGlite."""
from base64 import b64decode
from io import BytesIO
import os
from pathlib import Path
from unittest import SkipTest
from uuid import uuid4

if not os.getenv("WRITTEN_PGLITE") or os.getenv("WRITTEN_PROFILE_MODE") != "campus-us-sol61":
    raise SkipTest("use US worker mode and a local PGlite distribution for the pilot overlay")

from PIL import Image

import test_admission as admission


def png(size):
    data = BytesIO()
    Image.new("RGBA", size, "red").save(data, "PNG")
    return data.getvalue()


PET = png((512, 512))
STAMP = png((384, 576))
IDLE = {"pet": False, "origin": False}
BOTH = {"pet": True, "origin": True}


def install_legacy_cart(fixture):
    # public.users is a view over auth.users in this disposable fixture. Retain
    # 0534's real owner FK by pointing it at the fixture's backing table.
    migration = next(fixture.fixture.MIGRATIONS.glob("0534_*.sql")).read_text()
    fixture.sql(migration.replace("references public.users(id)", "references auth.users(id)"))


class DigitalNotebook(admission.AdmissionFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        install_legacy_cart(cls)
        cls.sql((admission.contract.HERE / "digital_notebook.sql").read_text())

    def test_legacy_receipts_discounts_and_owner_isolation(self):
        contract, = self.fixture.MIGRATIONS.parent.joinpath("tests").glob("0534_*.sql")
        self.sql(contract.read_text())

    def test_route_blocks_old_new_and_arbitrary_packs_even_after_expiry(self):
        def cart(pack, action="status"):
            return self.rpc("select * from api.sticker_share_checkout($1,$2,$3)",
                            [pack, action, "pickup" if action == "place" else None])

        ordered, arbitrary = str(uuid4()), str(uuid4())
        for pack in (ordered, self.batch):
            self.sql("""insert into private.personality_response_history(user_id,import_id,question_id,response)
                        values($1,$2,'Q'||repeat('a',24),'yes')""", [self.owner, pack])
            self.assertEqual(cart(pack, "opened")["status"], "discounted")
        receipt = cart(ordered, "place")
        self.assertIsNotNone(receipt["order_id"])
        self.route(self.owner)
        for state in ("paused=false", "paused=true", "paused=false,expires_at=now()-interval '1 second'"):
            self.sql("update private.campus_profile_routes set " + state)
            self.assertEqual(cart(ordered), receipt)
            for pack in (self.batch, arbitrary):
                result = cart(pack)
                self.assertEqual(result["status"], "disabled")
                self.assertIsNone(result["total_cents"])
                for action in ("opened", "place"):
                    with self.assertRaisesRegex(RuntimeError, "Sticker orders disabled"):
                        cart(pack, action)
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            self.rpc("select * from private.sticker_share_checkout($1)", [self.batch])
        self.assertEqual(self.sql("""select count(*)::int as carts,count(order_id)::int as orders
                                  from private.sticker_share_checkouts where user_id=$1""", [self.owner]),
                         [dict(carts=2, orders=1)])


class ClosedPilot(admission.AdmissionFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sql(next(cls.fixture.MIGRATIONS.glob("0549_*.sql")).read_text())
        cls.sql("""
        create table public.device_tokens(user_id uuid,token text,environment text default 'sandbox',
                                          primary key(user_id,token));
        create table private.push_config(id boolean primary key default true,url text,secret text);
        create schema net; create table net.calls(body jsonb);
        create function net.http_post(url text,headers jsonb,body jsonb) returns void
            language sql as $$ insert into net.calls values ($3) $$;
        -- The reduced profile fixture extracts function bodies without their original
        -- ACL statements from 0502, 0509, 0512 and 0516. Restore them in this test only.
        revoke all on function private.current_personality_card(jsonb), private.personality_card_selection(),
            private.personality_question_scope(uuid,uuid), private.personality_review_scope(uuid,uuid),
            private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[]),
            private.publish_personality_question_evidence(uuid,uuid,jsonb),
            private.replace_personality_questions(uuid,uuid,text,jsonb,text) from public,anon,authenticated;
        """)
        cls.sql(next(cls.fixture.MIGRATIONS.glob("0550_*.sql")).read_text())
        install_legacy_cart(cls)
        cls.stage = (admission.contract.HERE / "stage_workers.sql").read_text()
        cls.readiness = (admission.contract.HERE / "closed_readiness.sql").read_text()

    def snapshot(self):
        try:
            self.sql("begin read only")
            return self.sql(self.readiness)[0]
        finally:
            self.sql("rollback")

    def test_staging_permissions_gate_and_grow_delivery(self):
        self.sql("grant execute on function private.personality_card_selection() to public")
        with self.assertRaisesRegex(RuntimeError, "PUBLIC function"):
            self.sql(self.stage)
        self.sql("revoke execute on function private.personality_card_selection() from public")
        self.sql("grant select on private.personality_jobs to written_profile_worker")
        with self.assertRaisesRegex(RuntimeError, "Unexpected privileges"):
            self.sql(self.stage)
        self.sql("revoke select on private.personality_jobs from written_profile_worker")
        self.sql(self.stage)
        state = self.snapshot()
        self.assertEqual([k for k, v in state.items() if not v], ["art_gate_installed", "digital_notebook_installed"])
        self.sql((admission.contract.HERE / "digital_notebook.sql").read_text())
        self.assertTrue(self.snapshot()["digital_notebook_installed"])
        self.sql("grant execute on function private.sticker_share_checkout(uuid,text,text,jsonb) to authenticated")
        self.assertFalse(self.snapshot()["digital_notebook_installed"])
        self.sql("revoke execute on function private.sticker_share_checkout(uuid,text,text,jsonb) from authenticated")
        self.assertEqual(self.request(), "denied")
        self.assertEqual(self.process(), {"status": "idle"})
        self.sql(Path(__file__).with_name("pilot_art.sql").read_text())
        state = self.snapshot()
        self.assertTrue(all(state.values()), state)
        self.sql("grant execute on function private.lease_pet_art() to written_origin")
        self.assertFalse(self.snapshot()["private_worker_grants_exact"])
        self.sql("revoke execute on function private.lease_pet_art() from written_origin")
        self.sql("alter role written_pet login")
        self.assertFalse(self.snapshot()["logins_disabled_and_limited"])
        self.sql("alter role written_pet nologin")
        self.sql("grant written_origin to authenticated")
        self.assertFalse(self.snapshot()["logins_disabled_and_limited"])
        self.sql("revoke written_origin from authenticated")
        self.sql("grant select on private.push_config to written_profile_worker")
        self.assertFalse(self.snapshot()["worker_tables_denied"])
        self.sql("revoke select on private.push_config from written_profile_worker")
        self.assertTrue(all(self.snapshot().values()))

        # Synthetic provider, synthetic pg_net. Verify an opted-in cloud report
        # publishes one single-use delivery while both art lanes stay closed.
        self.enable()
        self.assertFalse(self.snapshot()["profile_closed"])
        self.sql("insert into private.push_config(url,secret) values ('https://example.invalid','fixture')")
        self.sql("insert into public.device_tokens(user_id,token) values ($1,repeat('a',64))", [self.owner])
        self.assertEqual(self.request(), "queued")
        self.assertTrue(self.rpc("""select armed from api.set_grow_notification(
            repeat('a',64),gen_random_uuid(),$1,true,(extract(epoch from now())*1000000)::bigint)
            """, [self.batch])["armed"])
        self.assertEqual(self.process()["status"], "complete")
        self.assertEqual(self.status(), "complete")
        call, = self.sql("select body from net.calls")
        self.assertEqual(set(call["body"]), {"category", "delivery_id"})
        self.assertEqual(call["body"]["category"], "grow")
        claim = "select user_id from public.claim_grow_notification($1)"
        args = [call["body"]["delivery_id"]]
        self.assertEqual(self.sql(claim, args), [{"user_id": self.owner}])
        self.assertEqual(self.sql(claim, args), [])
        self.assertTrue(self.snapshot()["artwork_idle"])


class PilotArt(admission.AdmissionFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sql(next(cls.fixture.MIGRATIONS.glob("0549_*.sql")).read_text())
        cls.sql(Path(__file__).with_name("pilot_art.sql").read_text())

    def setUp(self):
        super().setUp()
        self.addCleanup(self.sql, """delete from private.sticker_dispatch_config;
            delete from private.pet_art_service; delete from private.pet_art; delete from private.origin_art""")
        self.enable()
        self.complete_profile()
        self.city("St. Louis")
        self.key = uuid4().hex + uuid4().hex

    def complete_profile(self):
        self.assertEqual(self.request(), "queued")
        self.assertEqual(self.process()["status"], "complete")
        self.assertEqual(self.status(), "complete")

    def another(self, city):
        original = self.owner, self.batch
        try:
            self.owner, self.batch = str(uuid4()), str(uuid4())
            self.sql(self.fixture.seed_sql(self.owner, self.batch))
            self.sql("delete from private.personality_jobs where user_id=$1", [self.owner])
            self.addCleanup(self.sql, "delete from private.campus_profile_runs where user_id=$1", [self.owner])
            self.route(self.owner)
            self.sql("update private.campus_profile_budget set jobs_left=1,calls_left=3")
            self.archive.read.return_value = self.fixture.consent_bytes(self.owner)
            self.complete_profile()
            self.city(city)
            return self.owner, self.batch
        finally:
            self.owner, self.batch = original
            self.archive.read.return_value = self.fixture.consent_bytes(self.owner)

    def role(self, role, sql, *args):
        try:
            self.sql("set role " + role)
            return self.sql(sql, args)
        finally:
            self.sql("reset role")

    def configure(self):
        self.sql("""insert into private.sticker_dispatch_config(token_sha,enabled_until,pet_checked_until)
                 values(sha256(convert_to($1,'UTF8')),now()+interval '1 hour',now()+interval '30 minutes')""",
                 [self.key])

    def funds(self, pet, origin):
        self.sql("update private.sticker_dispatch_config set pet_leases_left=$1,origin_leases_left=$2",
                 [pet, origin])

    def balance(self):
        return self.sql("""select pet_leases_left as pet,origin_leases_left as origin
                           from private.sticker_dispatch_config""")[0]

    def tick(self, key=None):
        return self.role("anon", "select public.written_sticker_dispatch($1) as d", key or self.key)[0]["d"]

    def city(self, value):
        self.rpc("select payload from api.save_memory_hometown($1,$2)", [value, "US" if value else None])

    def stamp(self, owner=None, batch=None):
        return self.rpc("select (select payload from api.personality_origin_art($1)) as p",
                        [batch or self.batch], owner=owner)["p"]

    def pet(self, action="status", scope=None, owner=None, batch=None):
        return self.rpc("select (select payload from api.pet_sticker($1,$2,$3)) as p",
                        [batch or self.batch, action, scope], owner=owner)["p"]

    def queue(self, **who):
        pet = self.pet(**who)
        self.assertEqual(pet["state"], "available")
        self.assertIsNone(self.pet("request_v1", "stale", **who))
        self.assertEqual(self.pet("request_v1", pet["scope"], **who)["state"], "pending")
        return pet["scope"]

    def lease(self, lane):
        return self.role(lane + "_worker", f"select * from private.lease_{lane}_art()")

    def current(self, lane, ticket):
        return self.role(lane + "_worker", f"select private.{lane}_ticket_current($1) as ok", ticket)[0]["ok"]

    def finish(self, lane, ticket):
        value, data = ("description", PET) if lane == "pet" else ("Gateway Arch", STAMP)
        return self.role(lane + "_worker", f"select private.finish_{lane}_art($1,$2,decode($3,'hex')) as ok",
                         ticket, value, data.hex())[0]["ok"]

    def open(self, pet=1, origin=1):
        self.configure()
        self.funds(pet, origin)
        self.assertEqual(self.tick(), dict(pet=False, origin=True))
        self.assertEqual(self.lease("pet"), [])
        scope = self.queue()
        self.assertEqual(self.tick(), BOTH)
        return scope

    def test_operator_readback_is_private_and_does_not_lease_or_hide_expiries(self):
        def stats():
            try:
                self.sql("begin read only")
                row, = self.sql(Path(__file__).with_name("operations.sql").read_text())
            finally:
                self.sql("rollback")
            for private in (self.owner, self.batch, self.key, "St. Louis"):
                self.assertNotIn(private, str(row))
            return row

        self.assertFalse(stats()["pet_gate_open"])
        self.open()
        self.another("ST. LOUIS")
        row = stats()
        self.assertEqual((row["pet_due"], row["city_due"]), (1, 1))
        self.assertTrue(row["oldest_unresolved_pet_request"])
        self.assertEqual(self.balance(), dict(pet=1, origin=1))
        for lane in BOTH:
            self.assertEqual(len(self.lease(lane)), 1)
        row = stats()
        self.assertEqual((row["city_leased"], row["pet_leased"]), (1, 1))
        self.assertEqual((row["city_leases_left"], row["pet_leases_left"]), (0, 0))
        self.sql("""update private.sticker_dispatch_config set last_tick=now()-interval '5 minutes';
                    update private.pet_art set expires_at=now()-interval '1 minute', attempts=3;
                    update private.origin_art set leased_until=now()-interval '1 minute'""")
        row = stats()
        self.assertFalse(row["city_gate_open"] or row["pet_gate_open"])
        self.assertEqual((row["city_expired"], row["pet_expired"], row["pet_failed"]), (1, 1, 1))

    def test_off_until_authenticated_fresh_tick_and_explicit_caps(self):
        self.assertIsNone(self.pet())
        self.assertEqual(self.lease("origin"), [])
        self.configure()
        with self.assertRaisesRegex(RuntimeError, "Dispatch denied"):
            self.tick("0" * 64)
        self.assertEqual(self.tick(), IDLE)
        self.assertIsNone(self.pet())
        self.assertEqual(self.lease("origin"), [])
        self.sql("update private.sticker_dispatch_config set enabled_until='infinity'")
        with self.assertRaisesRegex(RuntimeError, "Dispatch denied"):
            self.tick()
        self.sql("update private.sticker_dispatch_config set enabled_until=now()+interval '1 hour'")
        for pair in [(1001, 1), (1, -1)]:
            with self.assertRaisesRegex(RuntimeError, "violates check constraint"):
                self.funds(*pair)
        self.funds(1, 2)
        self.sql("update private.sticker_dispatch_config set last_tick=now()-interval '4 minutes'")
        self.assertEqual(self.lease("origin"), [])
        self.assertIsNone(self.pet())
        self.assertEqual(self.tick(), dict(pet=False, origin=True))
        self.queue()
        self.sql("update private.sticker_dispatch_config set pet_checked_until=null")
        self.assertEqual(self.tick(), dict(pet=False, origin=True))
        self.assertEqual(self.lease("pet"), [])
        self.assertEqual(self.balance(), dict(pet=1, origin=2))
        self.assertEqual(self.lease("origin")[0]["city"], "St. Louis")
        self.assertEqual(self.balance(), dict(pet=1, origin=1))

    def test_delivery_equality_removal_and_shared_city_after_shutdown(self):
        scope = self.open()
        other, batch = self.another("ST. LOUIS")
        self.assertIsNone(self.pet("request_v1", scope, owner=other))
        tickets = {lane: self.lease(lane)[0]["ticket"] for lane in BOTH}
        self.assertEqual(self.balance(), dict(pet=0, origin=0))
        self.assertEqual(self.tick(), IDLE)
        self.assertIsNone(self.pet(owner=other, batch=batch))
        for lane, ticket in tickets.items():
            self.assertEqual(self.lease(lane), [])
            self.assertTrue(self.current(lane, ticket))
            self.assertTrue(self.finish(lane, ticket))
            self.assertFalse(self.finish(lane, ticket))
        self.sql("delete from private.sticker_dispatch_config; update private.campus_profile_routes set paused=true")
        self.assertEqual(b64decode(self.stamp()["originArt"]), STAMP)
        self.assertEqual(b64decode(self.stamp(other, batch)["originArt"]), STAMP)
        self.assertEqual(b64decode(self.pet()["png"]), PET)
        self.assertIsNone(self.pet("request_v1", "stale"))
        self.assertIsNone(self.pet(owner=other))
        self.assertIsNone(self.pet("remove", scope, owner=other))
        self.assertEqual(self.pet("remove", scope), dict(state="removed"))
        self.assertIsNone(self.pet()["png"])
        self.city(None)
        self.assertIsNone(self.stamp())
        self.assertEqual(b64decode(self.stamp(other, batch)["originArt"]), STAMP)

    def test_withdraw_during_a_lease_cannot_publish_or_requeue(self):
        scope = self.open(2, 2)
        tickets = {lane: self.lease(lane)[0]["ticket"] for lane in BOTH}
        self.assertEqual(self.pet("remove", scope), dict(state="removed"))
        self.city(None)
        self.assertEqual(self.pet("request_v1", scope)["state"], "removed")
        self.assertEqual(self.tick(), IDLE)
        for lane, ticket in tickets.items():
            self.assertFalse(self.current(lane, ticket))
            self.assertFalse(self.finish(lane, ticket))
            self.assertEqual(self.lease(lane), [])
        self.assertEqual(self.balance(), dict(pet=1, origin=1))

    def test_older_nonpilot_work_is_invisible_even_to_direct_worker_leases(self):
        self.city("Albany")
        self.open(2, 2)
        # Retain a valid desktop report and a prior explicit pet request.
        self.sql("delete from private.campus_profile_runs where user_id=$1", [self.owner])
        self.assertEqual(self.pet()["state"], "pending")
        self.assertEqual(self.stamp()["originCity"], "Albany")
        self.assertEqual(self.tick(), IDLE)
        for lane in BOTH:
            self.assertEqual(self.lease(lane), [])
        owner, batch = self.another("Seattle")
        self.queue(owner=owner, batch=batch)
        self.assertEqual(self.tick(), BOTH)
        self.assertEqual(self.lease("origin")[0]["city"], "Seattle")
        ticket = self.lease("pet")[0]["ticket"]
        self.assertEqual(self.sql("select user_id from private.pet_art where ticket=$1", [ticket]),
                         [dict(user_id=owner)])
        self.assertEqual(self.tick(), IDLE)
        for lane in BOTH:
            self.assertEqual(self.lease(lane), [])
        self.assertEqual(self.balance(), dict(pet=1, origin=1))
        self.assertEqual(self.sql("select attempts from private.pet_art where user_id=$1", [self.owner]),
                         [dict(attempts=0)])
        self.assertEqual(self.sql("select city from private.origin_art"), [dict(city="Seattle")])

    def test_route_and_report_checked_on_dispatch_lease_and_publication(self):
        self.open(2, 2)
        for change in (
            "update private.campus_profile_routes set paused=true",
            "update private.campus_profile_routes set expires_at=now()",
            "update private.campus_profile_routes set allowed_sources=array['chatgpt']",
            "update private.campus_profile_consent set revoked_at=now()",
            "update private.campus_profile_consent set submitted=0",
            "update private.campus_profile_runs set receipt=repeat('f',64)",
            "update private.campus_profile_runs set state='held',receipt=null",
            "update public.source_connections set record_count=record_count+1 where source='amazon'",
            "update public.distilled_records set removed_at=now() where data_type='personality_v4'",
        ):
            with self.subTest(change=change):
                self.sql("begin")
                try:
                    self.sql(change)
                    self.assertEqual(self.tick(), IDLE)
                    for lane in BOTH:
                        self.assertEqual(self.lease(lane), [])
                finally:
                    self.sql("rollback")
                self.sql("begin")
                try:
                    tickets = {lane: self.lease(lane)[0]["ticket"] for lane in BOTH}
                    self.sql(change)
                    for lane, ticket in tickets.items():
                        self.assertFalse(self.current(lane, ticket))
                        self.assertFalse(self.finish(lane, ticket))
                finally:
                    self.sql("rollback")
        self.assertEqual(self.tick(), BOTH)
        self.assertEqual(self.balance(), dict(pet=2, origin=2))

    def test_archive_provenance_stale_scheduler_and_stop(self):
        prefix = "chewy_orders__" + str(uuid4()).upper() + "__"
        page = prefix + "page-1.json.gz"
        for file in (prefix + "manifest.json.gz", page):
            self.sql("""insert into storage.objects(bucket_id,name,owner_id,version)
                        values('raw-source-archives',private.import_storage_root($1::uuid)||'/'||$2,$1::text,'1')""",
                     [self.owner, file])
        self.open()
        tickets = {lane: self.lease(lane)[0]["ticket"] for lane in BOTH}

        def path(file):
            return self.role("service_role", "select public.pet_archive_path($1,$2) as path",
                             tickets["pet"], file)[0]["path"]

        self.assertTrue(path(page).endswith("/" + page))
        self.assertIsNone(path("../" + page))
        for stop in ("update private.sticker_dispatch_config set last_tick=now()-interval '4 minutes'",
                     "update private.sticker_dispatch_config set enabled_until=now()",
                     "update private.campus_profile_routes set paused=true",
                     "delete from private.sticker_dispatch_config"):
            with self.subTest(stop=stop):
                self.sql("begin")
                try:
                    self.sql(stop)
                    self.assertIsNone(path(page))
                    for lane, ticket in tickets.items():
                        self.assertFalse(self.current(lane, ticket))
                        self.assertFalse(self.finish(lane, ticket))
                finally:
                    self.sql("rollback")
        self.sql("update storage.objects set version='2' where bucket_id='raw-source-archives'")
        self.assertIsNone(path(page))
        self.assertFalse(self.finish("pet", tickets["pet"]))
        self.city(None)
        self.assertFalse(self.finish("origin", tickets["origin"]))

    def test_no_refunds_or_attempt_reset(self):
        self.open(2, 4)
        for i in range(3):
            self.assertEqual(self.tick(), BOTH)
            for lane in BOTH:
                ticket = self.lease(lane)[0]["ticket"]
                self.assertEqual(self.lease(lane), [])
                call = ("private.finish_pet_art($1,'retry',null)" if lane == "pet"
                        else "private.fail_origin_art($1)")
                self.assertTrue(self.role(lane + "_worker", "select " + call + " as ok", ticket)[0]["ok"])
            self.assertEqual(self.tick(), IDLE)
            self.sql("update private.origin_art set retry_at=now(); update private.pet_art set due_at=now()")
            if i == 1:
                self.assertEqual(self.balance(), dict(pet=0, origin=2))
                self.assertEqual(self.tick(), dict(pet=False, origin=True))
                self.assertEqual(self.lease("pet"), [])
                self.funds(2, 2)
        self.assertEqual(self.pet()["state"], "failed")
        self.assertEqual(self.tick(), IDLE)
        for lane in BOTH:
            self.assertEqual(self.lease(lane), [])
        self.assertEqual(self.balance(), dict(pet=1, origin=1))

    def test_entry_point_grants_and_drain_guard(self):
        self.open()
        for role, call in (
            ("authenticated", "private.pet_sticker(null,null,null)"),
            ("service_role", "private.pet_archive_path(gen_random_uuid(),'x')"),
            ("authenticated", "public.pet_archive_path(gen_random_uuid(),'x')"),
            ("anon", "api.pet_sticker(null)"),
            ("pet_worker", "private.lease_origin_art()"),
            ("origin_worker", "private.lease_pet_art()"),
            ("pet_worker", "private.campus_sticker_reports"),
        ):
            with self.subTest(role=role, call=call), self.assertRaisesRegex(RuntimeError, "permission denied"):
                self.role(role, "select * from " + call)
        self.lease("pet")
        self.sql("delete from private.sticker_dispatch_config; delete from private.pet_art_service")
        with self.assertRaisesRegex(RuntimeError, "Stop and drain artwork"):
            self.sql(Path(__file__).with_name("pilot_art.sql").read_text())
