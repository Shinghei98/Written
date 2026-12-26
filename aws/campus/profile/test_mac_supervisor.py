"""Exercise the actual Mac SQL on disposable PostgreSQL before and after admission."""
from types import SimpleNamespace
from uuid import UUID, uuid4

import internal_testers as fleet
import personality_worker as worker
import test_profile_contract as contract


class MacSupervisor(contract.ProfileFixture):
    def setUp(self):
        # Keep the fixture's signed-in inputs without seeding isolated AWS runs.
        self.mac, self.cloud = uuid4(), uuid4()
        for owner in (self.mac, self.cloud):
            self.sql(self.fixture.seed_sql(owner, uuid4()))
        self.sql("update private.personality_jobs set ready_at=now()")

    def execute(self, query, params=()):
        for i in range(len(params)):
            query = query.replace("%s", "$"+str(i+1), 1)
        rows = self.sql(query, list(map(str, params)))
        result = [tuple(r.values()) for r in rows]
        if "join private.current_import_objects" in query:
            result = [(UUID(owner), version, root) for owner, version, root in result]
        return SimpleNamespace(fetchone=lambda: result[0] if result else None, fetchall=lambda: result)

    def test_owner_handoff_and_unaffected_mac_jobs(self):
        mac, cloud = self.mac, self.cloud
        self.assertFalse(worker.routes_installed(self))
        self.assertEqual(set(fleet.discover(self)), {mac, cloud})
        for name in ("dispatch.sql", "admission.sql"):
            self.sql((contract.HERE/name).read_text())
        self.assertTrue(worker.routes_installed(self))
        self.assertEqual(set(fleet.discover(self)), {mac, cloud})
        self.sql("""insert into private.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources)
                    values ($1, now()+interval '1 hour',1,array['chatgpt'])""", [str(cloud)])
        for change in (None, "paused=true", "jobs_left=0", "expires_at=now()-interval '1 day'"):
            if change:
                self.sql("update private.campus_profile_routes set " + change)
            self.assertEqual(set(fleet.discover(self)), {mac})
            self.sql("begin isolation level read committed read only")
            worker.require_mac_owner(self, mac)
            with self.assertRaises(worker.MacRouteBlocked):
                worker.require_mac_owner(self, cloud)
            self.sql("rollback")
        # An RLS-restricted login must never infer that an owner is unassigned.
        self.sql("grant usage on schema private to authenticated; set role authenticated")
        try:
            with self.assertRaises(worker.MacRouteBlocked):
                fleet.discover(self)
        finally:
            self.sql("reset role")
        self.sql("delete from private.campus_profile_routes")
        self.assertEqual(set(fleet.discover(self)), {mac, cloud})
