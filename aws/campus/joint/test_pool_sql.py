"""Exercise actual profile leases and spending checks on a disposable event."""
from pathlib import Path
from threading import Event
from time import monotonic
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from aws.campus.budget import test_budget as budget
import profile_worker as worker

PROFILE = Path(__file__).resolve().parents[1] / "profile"


class PoolClaims(TestCase):
    def setUp(self):
        f = budget.Spending()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.app, self.sql, self.event = f.app, f.sql, uuid4()
        self.sql((PROFILE / "warm_pool.sql").read_text())
        f.ready()
        self.store = self.app.store

    def open(self, *, ready=True):
        self.sql("""insert into private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,
                         max_active,launches_left,paused,starts_per_minute)
                    values($1,now()-interval '10 minutes',now()-interval '1 minute',
                           now()+interval '45 minutes',1,0,false,2)""", [str(self.event)])
        # Simulate the separately tested scheduler's first successful launch.
        self.sql("""update private.campus_profile_dispatch set last_tick=now();
                    update private.campus_profile_pool set last_launch=now()""")
        if ready:
            self.assertEqual(self.claim(), {})

    def signals(self):
        return self.sql("""select d.remaining,p.launches_left,p.next_start is not null as paced
                        from private.campus_profile_dispatch d join private.campus_profile_pool p
                        using(singleton)""")[0]

    def claim(self):
        return self.store.pool_take(self.event)

    def test_one_shot_lane_must_drain_and_switches_hold_exclusive_lock(self):
        def mode():
            # The single PGlite backend has PID 0, exposed as null by pg_locks.
            return self.sql("""select mode from pg_locks where coalesce(pid,0)=pg_backend_pid() and granted
                and locktype='advisory' and classid=hashtext('written_campus')::oid
                and objid=hashtext('profile_mode')::oid""")

        for routine in ("private.campus_profile_take('campus-us-sol61')",
                        f"public.written_profile_dispatch('{self.app.token}')",
                        f"public.written_profile_heartbeat('{self.app.token}')"):
            with self.subTest(routine=routine.split("(")[0]):
                self.sql("begin")
                try:
                    self.sql("select "+routine)
                    self.assertEqual(mode(), [{"mode": "ShareLock"}])
                finally:
                    self.sql("rollback")
        self.sql("begin")
        try:
            self.open(ready=False)
            self.assertEqual(mode(), [{"mode": "ExclusiveLock"}])
        finally:
            self.sql("rollback")
        self.assertEqual(self.app.request(), "queued")
        with self.assertRaisesRegex(RuntimeError, "Drain one-shot"):
            self.open()
        self.assertTrue(self.store.take()["ticket"])
        with self.assertRaisesRegex(RuntimeError, "Drain one-shot"):
            self.open()

    def test_new_event_cannot_reuse_readiness_or_exceed_prewarm_lead(self):
        self.open()
        with self.assertRaisesRegex(RuntimeError, "check constraint"):
            self.sql("update private.campus_profile_pool set prewarm_at=opens_at-interval '21 minutes'")
        self.sql("update private.campus_profile_pool set prewarm_at=opens_at-interval '20 minutes'")
        replacement = uuid4()
        self.sql("""update private.campus_profile_pool set event_id=$1, paused=false,
                    last_launch=now(),last_ready=now(),next_start=now()""", [str(replacement)])
        self.assertTrue(self.sql("""select e.paused and e.last_launch is null and e.last_ready is null
                and e.next_start is null and d.last_tick is null and d.last_signal is null as reset
                from private.campus_profile_pool e join private.campus_profile_dispatch d using(singleton)""")[0]["reset"])
        self.assertIsNone(self.claim())
        self.assertIsNone(self.store.pool_take(replacement))
        self.assertEqual(self.app.request(), "unavailable")
        self.sql("""update private.campus_profile_dispatch set last_tick=now();
                    update private.campus_profile_pool set paused=false,last_launch=now()""")
        self.assertEqual(self.app.request(), "unavailable")
        self.assertEqual(self.store.pool_take(replacement), {})
        self.sql("delete from private.campus_profile_pool")
        self.assertEqual(self.app.request(), "unavailable")
        self.app.role("anon", "select public.written_profile_heartbeat($1)", self.app.token)
        self.assertEqual(self.app.request(), "queued")

    def test_closed_defaults_ordinary_mode_and_direct_access(self):
        self.assertIsNone(self.claim())
        self.assertEqual(self.app.request(), "queued")
        self.assertEqual(self.app.process()["status"], "complete")
        for role in ("anon", "service_role", "authenticated", "written_profile_worker"):
            for query in ("select * from private.campus_profile_pool",
                          "select private.campus_profile_take_once('campus-us-sol61')",
                          "select private.written_profile_heartbeat('')",
                          "select private.written_profile_dispatch('')"):
                with self.subTest(role=role, query=query), self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.app.role(role, query)
            if role != "written_profile_worker":
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.app.role(role, "select private.campus_profile_pool_take($1)", str(self.event))

    def test_event_only_ticket_end_to_end_and_duplicate_pickup(self):
        self.open(ready=False)
        self.assertEqual(self.app.request(), "unavailable")
        self.assertEqual(self.claim(), {})
        self.assertEqual(self.app.request(), "queued")
        self.assertIsNone(self.store.take())
        self.assertIsNone(self.store.pool_take(uuid4()))
        for name in ("written_profile_dispatch", "written_profile_heartbeat"):
            with self.assertRaisesRegex(RuntimeError, "Dispatch denied"):
                self.app.role("anon", "select public."+name+"($1)", self.app.token)
        self.assertEqual(self.signals(), dict(remaining=2, launches_left=0, paced=False))

        def take():
            return worker.await_job(self.store, self.event, monotonic()+15, Event())

        outcome = worker.run_once(self.store, lambda owner, ticket: self.app.archive,
            take=take, check=lambda **kw: None,
            provider_factory=lambda verify: worker.BedrockProvider(verify=verify, send=self.app.send))
        self.assertEqual(outcome["status"], "complete")
        self.app.archive.release.assert_called_once()
        self.assertEqual(self.app.status(), "complete")
        self.assertEqual(self.claim(), {})
        self.assertEqual(self.signals(), dict(remaining=1, launches_left=0, paced=True))
        self.assertEqual(self.app.counters(), dict(attempts=1, submitted=1, reserved_calls=2))

    def test_prewarm_pause_and_shutdown_do_not_admit_or_claim(self):
        self.open()
        for updates in ("paused=true", "last_launch=null", "opens_at=now()+interval '5 minutes'",
                        "closes_at=now()+interval '14 minutes'"):
            with self.subTest(updates=updates):
                self.sql("begin;update private.campus_profile_pool set "+updates)
                try:
                    self.assertEqual(self.app.request(), "unavailable")
                    self.assertEqual(self.claim(), {} if updates.startswith("opens_at") else None)
                    self.assertEqual(self.app.status(), "absent")
                finally:
                    self.sql("rollback")
        self.assertEqual(self.app.request(), "queued")
        for updates in ("last_tick=null", "last_tick=now()-interval '4 minutes'",
                        "last_tick=now()+interval '3 minutes'", "enabled_until=now()", "remaining=0"):
            with self.subTest(updates=updates):
                self.sql("begin;update private.campus_profile_dispatch set "+updates)
                self.assertIsNone(self.claim())
                self.sql("rollback")
        self.assertEqual(self.signals(), dict(remaining=2, launches_left=0, paced=False))
        self.assertEqual(self.app.counters()["attempts"], 0)

    def test_event_close_stops_inflight_ticket_even_with_longer_consent(self):
        self.open()
        self.assertEqual(self.app.request(), "queued")
        self.assertTrue(self.sql("""select r.authorized_until=e.closes_at and c.valid_until>e.closes_at as capped
                from private.campus_profile_runs r join private.campus_profile_consent c using(user_id,import_id)
                cross join private.campus_profile_pool e""")[0]["capped"])
        publish = self.store.complete

        def finish(ticket, report):
            # Expire the event between a simulated send and publication,
            # while both the worker's 120-second lease and consent are live.
            for change in ("update private.campus_profile_pool set prewarm_at=now()-interval '30 minutes',"
                           "opens_at=now()-interval '20 minutes',closes_at=now()",
                           "update private.campus_profile_pool set event_id=gen_random_uuid()",
                           "delete from private.campus_profile_pool"):
                with self.subTest(change=change):
                    self.sql("begin")
                    try:
                        self.sql(change)
                        for action in ("current", "refresh", "send"):
                            self.assertFalse(self.store.guard(ticket, action))
                        self.assertFalse(publish(ticket, report))
                        self.assertEqual(self.app.counters()["submitted"], 1)
                    finally:
                        self.sql("rollback")
            # The exact same report and ticket succeed inside the original window.
            return publish(ticket, report)

        with patch.object(self.store, "complete", finish):
            outcome = worker.run_once(self.store, lambda owner, ticket: self.app.archive,
                take=self.claim, check=lambda **kw: None,
                provider_factory=lambda verify: worker.BedrockProvider(verify=verify, send=self.app.send))
        self.assertEqual(outcome["status"], "complete")

    def test_held_reservation_and_expiry_never_deliver(self):
        self.open()
        self.assertEqual(self.app.request(), "queued")
        self.sql("update private.campus_spend_lane set enabled=false where lane='profile'")
        self.assertIsNone(self.claim())
        self.sql("update private.campus_spend_lane set enabled=true, unit_max=51 where lane='profile'")
        self.assertEqual(self.claim(), {})
        self.assertEqual(self.app.status(), "held")
        self.sql("update private.campus_spend_lane set unit_max=50 where lane='profile'")
        self.sql("update private.campus_profile_runs set state='queued',authorized_until=now()+interval '5 minutes'")
        self.assertEqual(self.claim(), {})
        self.assertEqual(self.app.status(), "held")
        self.assertEqual(self.signals(), dict(remaining=2, launches_left=0, paced=False))
        self.assertEqual(self.app.counters()["attempts"], 0)

    def test_claim_cadence_and_concurrency_bound(self):
        self.open()
        self.assertEqual(self.app.request(), "queued")
        first = UUID(self.claim()["ticket"])
        self.assertTrue(self.store.guard(first, "current"))
        other, batch = str(uuid4()), str(uuid4())
        self.sql(self.app.fixture.seed_sql(other, batch))
        self.sql("delete from private.personality_jobs where user_id=$1", [other])
        self.app.route(other)
        self.sql("update private.campus_profile_budget set jobs_left=1,calls_left=3")
        self.sql("update private.campus_profile_dispatch set remaining=3")
        self.assertEqual(self.app.request(owner=other, batch=batch), "queued")
        self.assertEqual(self.claim(), {})
        self.sql("update private.campus_profile_pool set next_start=now()")
        self.assertEqual(self.claim(), {})
        self.sql("update private.campus_profile_pool set max_active=2")
        job = self.claim()
        self.assertEqual(job["data"]["owner"], other)
        self.assertNotEqual(UUID(job["ticket"]), first)
        self.assertEqual(self.signals(), dict(remaining=2, launches_left=0, paced=True))
