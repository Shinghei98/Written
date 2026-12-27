"""Exercise the optional readiness snapshot on an isolated ClosedPilot fixture."""
from pathlib import Path
from unittest import TestCase

from aws.campus.dispatch import test_pilot_art
import pool_readiness


PROFILE = Path(pool_readiness.__file__).parent


class PoolReadiness(TestCase):
    def test_legacy_partial_closed_and_drift(self):
        app = test_pilot_art.ClosedPilot()
        self.addCleanup(app.doClassCleanups)
        app.setUpClass()
        app.sql(app.stage)
        app.sql((PROFILE.parent / "dispatch/pilot_art.sql").read_text())
        app.sql((PROFILE / "digital_notebook.sql").read_text())
        legacy = app.snapshot()
        self.assertEqual(len(legacy), 10)
        self.assertTrue(all(legacy.values()))
        app.sql((PROFILE.parent / "budget/spending.sql").read_text())
        self.assertEqual(app.snapshot(), legacy)

        app.readiness = pool_readiness.render()
        with self.assertRaisesRegex(RuntimeError, "campus_profile_pool"):
            app.snapshot()
        app.sql((PROFILE / "warm_pool.sql").read_text())
        self.assertFalse(app.snapshot()["pool_routines_exact"])
        app.sql((PROFILE / "warm_dispatch.sql").read_text())
        closed = app.snapshot()
        self.assertEqual({k: closed[k] for k in legacy}, legacy)
        self.assertTrue(all(closed.values()), closed)

        take = "private.campus_profile_pool_take(uuid)"
        dispatch = "public.written_profile_pool_dispatch(text,uuid,integer,integer)"
        for change, flag in (
            ("alter role written_profile_job login", "logins_disabled_and_limited"),
            (f"revoke execute on function {take} from written_profile_worker", "private_worker_grants_exact"),
            (f"grant execute on function {take} to written_pet", "private_worker_grants_exact"),
            (f"grant execute on function {take} to authenticated", "pool_routines_exact"),
            (f"grant execute on function {take} to written_profile_job", "pool_routines_exact"),
            (f"grant execute on function {dispatch} to public", "rpc_grants_exact"),
            (f"revoke execute on function {dispatch} from anon", "rpc_grants_exact"),
            (f"grant execute on function {dispatch} to anon with grant option", "pool_routines_exact"),
            (f"alter function {dispatch} security invoker", "pool_routines_exact"),
            ("grant execute on function private.campus_profile_take_once(text) to anon", "pool_routines_exact"),
            ("grant execute on function private.spend_settle(uuid,bigint,uuid) to anon", "pool_routines_exact"),
            ("create function public.written_profile_pool_dispatch(text) returns int language sql as $$ select 1 $$",
             "pool_routines_exact"),
            ("alter table private.campus_profile_pool disable row level security", "pool_tables_private"),
            ("create policy exposed on private.campus_profile_pool using (true)", "pool_tables_private"),
            ("grant select(event_id) on private.campus_profile_pool to anon", "pool_tables_private"),
            ("grant select on private.campus_spend_ledger to authenticated", "pool_tables_private"),
            ("alter table private.campus_profile_runs disable trigger campus_profile_pool_admit", "pool_gates_installed"),
            ("alter table private.campus_profile_pool disable trigger campus_profile_pool_cutoff", "pool_gates_installed"),
            ("alter table private.campus_profile_runs disable trigger spend_profile", "pool_gates_installed"),
            ("""insert into private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,
                max_active,launches_left,starts_per_minute)
                values(gen_random_uuid(),now(),now(),now()+interval '1 hour',1,0,1)""", "pool_empty"),
            ("""insert into private.campus_spend_month(month_start) values(private.spend_month());
                insert into private.campus_spend_lane(month_start,lane,enabled,ceiling,unit_max,
                    max_units,student_units,review)
                values(private.spend_month(),'profile',true,1,1,1,1,gen_random_uuid())""","spending_closed"),
            ("""insert into private.campus_spend_month(month_start,enabled,ceiling,per_student,approval)
                values(private.spend_month(),true,1,1,gen_random_uuid())""", "spending_closed"),
        ):
            with self.subTest(change=change):
                app.sql("begin; " + change)
                try:
                    self.assertFalse(app.sql(app.readiness)[0][flag])
                finally:
                    app.sql("rollback")
        self.assertEqual(app.snapshot(), closed)
