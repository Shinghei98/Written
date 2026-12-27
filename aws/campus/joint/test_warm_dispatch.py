"""Real dispatch, lease, attendance and spending gates in a disposable database."""
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from aws.campus.budget import test_budget as budget


class PoolDispatch(TestCase):
    def setUp(self):
        f = budget.Spending()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.app, self.sql, self.event = f.app, f.sql, uuid4()
        for name in ("warm_pool", "warm_dispatch"):
            self.sql((Path(__file__).resolve().parents[1]/"profile"/(name+".sql")).read_text())
        f.ready()
        self.sql("""insert into private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,
                          max_active,launches_left,paused,starts_per_minute)
                    values($1,now()-interval '10 minutes',now()-interval '1 minute',
                           now()+interval '45 minutes',16,18,false,8)""", [str(self.event)])
        self.sql("update private.campus_profile_dispatch set remaining=50")

    def tick(self, active, *, capacity=16, token=None, event=None, role="anon"):
        return self.app.role(role, "select public.written_profile_pool_dispatch($1,$2,$3,$4) as n",
                             token or self.app.token,str(event or self.event),active,capacity)[0]["n"]

    def test_launches_do_not_spend_claims_or_admit_before_readiness(self):
        self.assertEqual(self.tick(0),8)
        self.assertEqual(self.tick(0),0)
        self.assertEqual(self.app.request(),"unavailable")
        self.assertEqual(self.app.store.pool_take(self.event),{})
        self.assertEqual(self.app.request(),"queued")
        self.sql("update private.campus_profile_pool set last_launch=now()-interval '60 seconds'")
        self.assertEqual(self.tick(8),8)
        self.sql("update private.campus_profile_pool set last_launch=now()-interval '60 seconds'")
        self.assertEqual(self.tick(13),2)
        self.assertEqual(self.sql("select remaining from private.campus_profile_dispatch")[0]["remaining"],50)
        self.assertTrue(self.app.store.pool_take(self.event)["ticket"])
        self.assertEqual(self.sql("select remaining from private.campus_profile_dispatch")[0]["remaining"],49)

    def test_prestart_pause_drain_and_exhaustion(self):
        self.sql("update private.campus_profile_pool set opens_at=now()+interval '5 minutes'")
        self.assertEqual(self.tick(0),8)
        self.assertEqual(self.app.store.pool_take(self.event),{})
        self.assertEqual(self.app.request(),"unavailable")
        self.sql("update private.campus_profile_pool set paused=true,last_launch=null")
        self.assertEqual(self.tick(0),0)
        self.sql("update private.campus_profile_pool set paused=false")
        self.sql("update private.campus_spend_lane set enabled=false")
        self.assertEqual(self.tick(0),0)
        self.sql("update private.campus_spend_lane set enabled=true")
        self.sql("update private.campus_profile_dispatch set remaining=0")
        self.assertEqual(self.tick(0),0)
        self.sql("update private.campus_profile_dispatch set remaining=10")
        self.sql("""update private.campus_profile_pool set opens_at=now()-interval '5 minutes',
                    closes_at=now()+interval '14 minutes'""")
        self.assertEqual(self.tick(0),0)

    def test_saturated_tick_reclaims_only_before_send(self):
        self.assertEqual(self.tick(0),8)
        self.assertEqual(self.app.store.pool_take(self.event),{})
        self.assertEqual(self.app.request(),"queued")
        for sent, status in ((False,"queued"),(True,"held")):
            self.sql("update private.campus_profile_pool set next_start=null")
            ticket = self.app.store.pool_take(self.event)["ticket"]
            if sent:
                self.assertTrue(self.app.store.guard(ticket,"send"))
            self.sql("update private.campus_profile_runs set expires=now()-interval '1 second'")
            self.sql("update private.campus_profile_dispatch set last_tick=null")
            self.assertEqual(self.tick(16),0)
            self.assertFalse(self.app.store.guard(ticket,"refresh"))
            self.assertEqual(self.app.status(),status)

    def test_drain_holds_unclaimed_and_expired_presend_without_losing_a_live_lease(self):
        self.assertEqual(self.tick(0), 8)
        self.assertEqual(self.app.store.pool_take(self.event), {})
        self.assertEqual(self.app.request(), "queued")
        for case in ("queued", "lost", "active"):
            with self.subTest(case=case):
                self.sql("begin")
                try:
                    if case != "queued":
                        ticket = self.app.store.pool_take(self.event)["ticket"]
                    if case == "lost":
                        self.sql("update private.campus_profile_runs set expires=now()-interval '1 second'")
                    self.sql("""update private.campus_profile_pool set closes_at=now()+interval '14 minutes'""")
                    self.assertEqual(self.tick(16), 0)
                    self.assertEqual(self.app.status(), "running" if case == "active" else "held")
                    if case != "queued":
                        self.assertEqual(self.app.store.guard(ticket, "current"), case == "active")
                    self.assertIsNone(self.app.store.pool_take(self.event))
                    self.assertEqual(self.app.counters()["submitted"], 0)
                    self.assertEqual(self.sql("select count(*)::int as n from private.campus_spend_ledger"),
                                     [{"n": 1}])
                finally:
                    self.sql("rollback")

    def test_capacity_drift_denied_before_debit(self):
        before = self.sql("select launches_left, last_launch from private.campus_profile_pool")
        for capacity in (None, 2, 17):
            with self.subTest(capacity=capacity), self.assertRaises(RuntimeError):
                self.tick(0, capacity=capacity)
        self.assertEqual(self.sql("select launches_left, last_launch from private.campus_profile_pool"), before)
        self.assertEqual(self.tick(0), 8)

    def test_denies_untrusted_requests(self):
        for bad in (dict(token="f"*64),dict(event=uuid4()),dict(active=-1),dict(active=17),
                    dict(role="authenticated"),dict(role="written_profile_worker")):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.tick(**dict({"active":0},**bad))
        self.assertEqual(self.tick(15),1)
