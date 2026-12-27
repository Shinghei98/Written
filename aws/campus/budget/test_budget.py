"""Real profile and art RPCs with disposable PGlite, synthetic identities and fake prices."""
from pathlib import Path
import unittest
from uuid import uuid4

import test_pilot_art as art


HERE = Path(__file__).resolve().parent
# Arbitrary test units. No real price, allowance or key is used.
FIXTURE = """
insert into private.campus_spend_month(month_start,enabled,ceiling,per_student,approval)
    values(private.spend_month(),true,1000,500,gen_random_uuid());
insert into private.campus_spend_lane(month_start,lane,enabled,ceiling,unit_max,max_units,student_units,review)
    select private.spend_month(),lane,true,800,price,100,10,gen_random_uuid()
      from (values('profile',50),('pet',120),('origin',180)) x(lane,price);
"""


class Spending(unittest.TestCase):
    def setUp(self):
        # A new in-memory database per test. Start with seeded users but no
        # authorized job. The synthetic workers cannot access a live socket.
        app = self.app = art.PilotArt()
        self.addCleanup(app.doClassCleanups)
        app.setUpClass()
        self.addCleanup(app.doCleanups)
        art.admission.AdmissionFixture.setUp(app)
        self.sql = app.sql
        self.sql((HERE / "spending.sql").read_text())
        app.key = uuid4().hex + uuid4().hex

    def ready(self):
        self.sql(FIXTURE)
        self.app.enable()

    def notebook(self):
        self.ready()
        self.app.complete_profile()
        self.app.city("St. Louis")
        return self.app.open(3, 3)

    def balances(self):
        return {r['lane']: r['total'] for r in self.sql("""
            select lane,sum(coalesce(actual,reserved))::int as total
            from private.campus_spend_ledger group by lane""")}

    def settle(self, lane, cost, evidence=None):
        return self.sql("""select private.spend_settle(
            (select id from private.campus_spend_ledger where lane=$1),$2,$3) as settled""",
                        [lane, cost, evidence or str(uuid4())])[0]["settled"]

    def test_empty_and_disabled_defaults_rollback_admission_without_consuming_jobs(self):
        self.app.enable()
        self.assertEqual(self.app.request(), "unavailable")
        self.sql("insert into private.campus_spend_month(month_start) values(private.spend_month())")
        self.assertEqual(self.app.request(), "unavailable")
        self.assertEqual(self.app.budget(), {"jobs_left": 1, "calls_left": 3})
        self.assertEqual(self.app.status(), "absent")
        self.assertEqual(self.balances(), {})
        for role in ("authenticated", "anon", "service_role", "written_profile_worker", "pet_worker", "origin_worker"):
            for sql in ("select * from private.campus_spend_ledger",
                        "update private.campus_spend_month set enabled=true",
                        "select private.spend_settle(gen_random_uuid(),0,gen_random_uuid())"):
                with self.subTest(role=role, sql=sql), self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.app.role(role, sql)

    def test_worst_case_reserved_once_and_exact_cap_can_finish(self):
        self.ready()
        self.sql("update private.campus_spend_month set ceiling=100,per_student=100")
        self.assertEqual(self.app.request(), "queued")
        self.assertEqual(self.app.request(), "queued")
        self.assertEqual(self.balances(), {"profile": 100})
        with self.assertRaisesRegex(RuntimeError, "attempt still active"):
            self.settle("profile", 0)
        self.assertEqual(self.app.process()["status"], "complete")
        self.app.send.assert_called_once()
        self.assertEqual(self.app.request(), "complete")
        self.assertEqual(self.balances(), {"profile": 100})
        receipt = str(uuid4())
        self.assertTrue(self.settle("profile", 36, receipt))
        self.assertFalse(self.settle("profile", 36, receipt))
        with self.assertRaisesRegex(RuntimeError, "settlement conflict"):
            self.settle("profile", 35, receipt)
        self.assertEqual(self.balances(), {"profile": 36})

    def test_paused_after_admission_prevents_paid_send(self):
        self.ready()
        self.assertEqual(self.app.request(), "queued")
        ticket = self.app.store.take()["ticket"]
        self.sql("update private.campus_spend_lane set enabled=false where lane='profile'")
        with self.assertRaisesRegex(RuntimeError, "paid-profile-paused"):
            self.app.store.guard(ticket, "send")
        self.assertEqual(self.app.counters()["submitted"], 0)
        self.assertEqual(self.balances(), {"profile": 100})
        self.assertEqual(self.app.revoke(), "revoked")
        self.assertTrue(self.settle("profile", 0))

    def test_capacity_failures_are_atomic_and_do_not_steal_existing_allowances(self):
        self.ready()
        self.sql("update private.campus_spend_lane set ceiling=99 where lane='profile'")
        self.assertEqual(self.app.request(), "unavailable")
        self.sql("update private.campus_spend_lane set ceiling=100 where lane='profile'; "
                 "update private.campus_spend_month set per_student=99")
        self.assertEqual(self.app.request(), "unavailable")
        self.assertEqual(self.balances(), {})
        self.sql("update private.campus_spend_month set per_student=100")
        self.assertEqual(self.app.request(), "queued")
        self.assertEqual(self.balances(), {"profile": 100})
        self.assertEqual(self.app.budget(), {"jobs_left": 0, "calls_left": 1})

    def test_deletion_timeout_and_lost_lease_do_not_release_unknown_charges(self):
        scope = self.notebook()
        ticket = self.app.lease("origin")[0]["ticket"]
        self.app.lease("pet")
        self.assertEqual(self.balances(), {"profile": 100, "pet": 120, "origin": 180})
        with self.assertRaisesRegex(RuntimeError, "attempt still active"):
            self.settle("origin", 0)
        self.app.role("origin_worker", "select private.fail_origin_art($1)", ticket)
        self.sql("""update private.origin_art set retry_at=now()-interval '1 minute';
                 update private.pet_art set expires_at=now()-interval '1 minute',due_at=now()-interval '1 minute'""")
        self.assertEqual(self.app.tick(), art.IDLE)
        self.assertEqual(self.app.lease("origin"), [])
        self.assertEqual(self.app.lease("pet"), [])
        self.assertEqual(self.app.balance(), {"pet": 2, "origin": 2})
        self.assertEqual(self.app.pet("remove", scope), {"state": "removed"})
        self.assertEqual(self.balances()["pet"], 120)
        self.assertTrue(self.settle("origin", 30))
        self.assertEqual(self.app.tick(), {"pet": False, "origin": True})
        self.assertNotEqual(self.app.lease("origin")[0]["ticket"], ticket)
        self.assertEqual(self.balances()["origin"], 210)

    def test_independent_pauses_and_overspend_incident_keep_saved_results(self):
        scope = self.notebook()
        self.sql("update private.campus_spend_lane set enabled=false where lane='origin'")
        self.assertEqual(self.app.tick(), {"origin": False, "pet": True})
        pet = self.app.lease("pet")[0]["ticket"]
        self.assertTrue(self.app.current("pet", pet))
        self.sql("update private.campus_spend_lane set enabled=true where lane='origin'")
        city = self.app.lease("origin")[0]["ticket"]
        self.assertTrue(self.app.current("origin", city))
        self.assertTrue(self.app.finish("pet", pet))
        self.assertTrue(self.settle("pet", 121))
        self.assertFalse(self.sql("select enabled from private.campus_spend_month")[0]["enabled"])
        self.assertFalse(self.app.current("origin", city))
        self.assertEqual(self.app.pet()["state"], "ready")
        self.assertEqual(self.app.pet("remove", scope), {"state": "removed"})
        self.assertEqual(self.app.status(), "complete")
        self.assertEqual(self.balances()["pet"], 121)

    def test_optional_work_pauses_before_85_percent_and_student_total_spans_lanes(self):
        self.notebook()
        self.sql("update private.campus_spend_month set ceiling=300,per_student=250")
        self.assertEqual(self.app.tick(), {"pet": True, "origin": False})
        self.sql("update private.campus_spend_month set per_student=300")
        self.assertEqual(self.app.tick(), {"pet": True, "origin": False})
        self.sql("update private.campus_spend_month set ceiling=1000")
        self.assertEqual(self.app.tick(), art.BOTH)
        self.app.lease("origin")
        self.assertEqual(self.app.tick(), art.IDLE)
        self.assertEqual(self.app.lease("pet"), [])
        self.assertTrue(self.settle("profile", 0))
        self.assertEqual(len(self.app.lease("pet")), 1)
        self.assertEqual(self.balances(), {"profile": 0, "origin": 180, "pet": 120})

    def test_shared_edition_books_once_and_final_lease_does_not_block_a_valid_ticket(self):
        self.notebook()
        self.app.another("ST. LOUIS")
        self.sql("update private.campus_spend_lane set ceiling=unit_max where lane='origin'")
        ticket = self.app.lease("origin")[0]["ticket"]
        self.assertEqual(self.app.lease("origin"), [])
        self.assertEqual(self.balances(), {"origin": 180, "profile": 200})
        self.assertTrue(self.app.current("origin", ticket))
        self.assertTrue(self.app.finish("origin", ticket))
        self.assertTrue(self.app.stamp()["originArt"])

    def test_warning_and_closure_are_read_only_and_preserve_existing_notebook(self):
        def report():
            try:
                self.sql("begin read only")
                rows = self.sql((HERE / "operations.sql").read_text())
                for value in (self.app.owner, self.app.batch, self.app.key, "St. Louis"):
                    self.assertNotIn(value, str(rows))
                return {row["lane"]: row["status"] for row in rows}
            finally:
                self.sql("rollback")
        self.assertEqual(set(report().values()), {"closed"})
        self.ready()
        self.app.complete_profile()
        self.app.city("St. Louis")
        self.app.configure()
        self.app.funds(2, 2)
        self.app.tick()
        grant = self.app.pet()["scope"]
        self.sql("update private.campus_spend_month set ceiling=140,per_student=140")
        self.assertEqual(set(report().values()), {"warning"})
        self.assertIsNone(self.app.pet("request_v1", grant))
        self.assertEqual(self.sql("select * from private.pet_art"), [])
        self.sql("update private.campus_spend_month set ceiling=110,per_student=110")
        self.assertEqual(report()["pet"], "optional paused")
        self.sql("update private.campus_spend_month set ceiling=100,per_student=100")
        self.assertEqual(set(report().values()), {"exhausted"})
        self.assertEqual(self.app.status(), "complete")

    def test_unit_caps_survive_zero_cost_and_reprice_blocks_outstanding_tickets(self):
        self.notebook()
        self.sql("update private.campus_spend_lane set student_units=1 where lane='origin'")
        ticket = self.app.lease("origin")[0]["ticket"]
        self.assertTrue(self.app.current("origin", ticket))
        self.sql("update private.campus_spend_month set ceiling=250,per_student=250")
        self.assertFalse(self.app.current("origin", ticket))
        self.sql("update private.campus_spend_month set ceiling=1000,per_student=250")
        self.assertFalse(self.app.current("origin", ticket))
        self.sql("update private.campus_spend_month set per_student=500")
        self.assertTrue(self.app.current("origin", ticket))
        self.sql("update private.campus_spend_lane set unit_max=unit_max+1 where lane='origin'")
        self.assertFalse(self.app.current("origin", ticket))
        self.app.role("origin_worker", "select private.fail_origin_art($1)", ticket)
        self.assertTrue(self.settle("origin", 0))
        self.sql("update private.origin_art set retry_at=now()-interval '1 minute'")
        self.assertEqual(self.app.tick(), {"pet": True, "origin": False})
        self.assertEqual(self.app.lease("origin"), [])
        self.assertEqual(self.app.balance(), {"pet": 3, "origin": 2})


class ClosedInstall(unittest.TestCase):
    def test_real_profile_and_art_grants_stay_exact_and_all_controls_stay_closed(self):
        app = art.ClosedPilot()
        self.addCleanup(app.doClassCleanups)
        app.setUpClass()
        app.sql(app.stage)
        app.sql((HERE.parent / "dispatch/pilot_art.sql").read_text())
        app.sql((HERE.parent / "profile/digital_notebook.sql").read_text())
        self.assertTrue(all(app.snapshot().values()))
        app.sql((HERE / "spending.sql").read_text())
        state = app.snapshot()
        self.assertEqual(len(state), 10)
        self.assertTrue(all(state.values()), state)
        self.assertEqual(app.sql("select * from private.campus_spend_month"), [])
        self.assertEqual(app.sql("select * from private.campus_spend_lane"), [])
        self.assertEqual(app.sql("select * from private.campus_spend_ledger"), [])
