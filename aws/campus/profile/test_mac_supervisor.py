"""Exercise Mac selection and publication on a disposable PGlite database.

Set WRITTEN_MAC_SCRIPTS to a directory containing the exact reviewed 0547
backport to repeat the checks against it. Never load a daemon or its settings.
"""
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import internal_testers as fleet
import personality_worker as worker
import prepare_mac_routes
import test_profile_contract as contract


def reviewed_pair(directory):
    """Load only verified source bytes. Keep the newer AWS imports intact."""
    modules = {}
    for name in ("personality_worker", "internal_testers"):
        path = Path(directory) / (name + ".py")
        source = path.read_bytes()
        if sha256(source).hexdigest() != prepare_mac_routes.ROUTED[path.name]:
            raise ValueError("Unreviewed 0547 supervisor")
        module = ModuleType(name)
        module.__file__ = str(path.resolve())
        modules[name] = module
        with patch.dict(sys.modules, modules):
            exec(compile(source, module.__file__, "exec"), vars(module))
    return modules["personality_worker"], modules["internal_testers"]


if os.getenv("WRITTEN_MAC_SCRIPTS"):
    worker, fleet = reviewed_pair(os.environ["WRITTEN_MAC_SCRIPTS"])


class Rows(list):
    def fetchone(self):
        return self[0] if self else None

    def fetchall(self):
        return list(self)


class MacDatabase(contract.ProfileFixture):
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
        return Rows(result)

    @contextmanager
    def transaction(self, *, force_rollback=False):
        self.sql("begin")
        try:
            yield
        except BaseException:
            self.sql("rollback")
            raise
        else:
            self.sql("rollback" if force_rollback else "commit")

    def pipeline(self):
        return nullcontext()


class MacSupervisor(MacDatabase):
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


class MacPublication(MacDatabase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ("dispatch.sql", "admission.sql"):
            cls.sql((contract.HERE/name).read_text())

    def setUp(self):
        super().setUp()
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("live network")))
        self.enterContext(patch.object(worker, "database", side_effect=AssertionError("live database")))
        root = Path(self.enterContext(TemporaryDirectory()))
        worker.ex._save(root/"scope.json", dict(owner_id=str(self.cloud), project="x"*20))
        worker.ex._save(root/"owner.key", b"x"*32)
        self.project = fleet.Tester(worker.Project(root), self.cloud, fleet.discover(self)[self.cloud])
        self.enterContext(patch.object(self.project, "borrow_connection", side_effect=lambda: nullcontext(self)))
        self.read = self.enterContext(patch.object(self.project.storage, "read",
                                                   side_effect=AssertionError("unexpected Storage read")))
        with self.transaction():
            self.job = self.project.pending(self)
            self.assertIsNotNone(self.job)
            self.files = self.project.files(self)
        self.addCleanup(self.sql, "delete from private.campus_profile_routes")

    def assign(self):
        self.sql("""insert into private.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources)
                    values ($1, now()+interval '1 hour',1,array['chatgpt'])""", [str(self.cloud)])

    def publication(self):
        # finish() obtains this transaction before sending the receipt, marking
        # the import complete, or updating claims and the card deck.
        return worker._stable_inputs(self.project, self.job, self.project.root/"objects",
                                     self.files, write=True)

    def assert_no_stale_publication(self):
        # A plausible offline result was prepared while the owner was eligible.
        # Exercise finish() through the real guard. No model, cloud or receipt I/O.
        def receipt(*, output, **kwargs):
            output.mkdir()
            proof = dict(review_mode=worker.DIRECT, chatgpt_import_id=self.job["import_id"])
            return self.cloud, proof, "d"*64

        guard = Mock(files=self.files)
        with (TemporaryDirectory(dir=self.project.root) as folder,
              patch.object(worker, "verified_receipt", side_effect=receipt),
              patch.object(worker, "published_names", return_value=None),
              patch.object(worker, "focused_deck", return_value=([], None)),
              patch.object(worker, "_publish", side_effect=AssertionError("stale receipt")),
              patch.object(self.project, "_route_db", self),
              self.assertRaises(worker.MacRouteBlocked)):
            worker.finish(self.project, Path(folder), self.job, verification=guard)
        guard.assert_not_called()
        self.assertFalse((self.project.root/"latest.json").exists())

    def test_stale_watcher_cannot_read_report_progress_or_publish_after_handoff(self):
        with self.publication() as (db, files):
            self.assertIs(db, self)
            self.assertEqual(files, self.files)
        self.assign()
        for change in (None, "paused=true", "paused=false,jobs_left=0",
                       "jobs_left=1,expires_at=now()-interval '1 hour'"):
            with self.subTest(change=change):
                if change:
                    self.sql("update private.campus_profile_routes set " + change)
                self.assertNotIn(self.cloud, fleet.discover(self))
                with self.assertRaises(worker.MacRouteBlocked):
                    self.project.validate_marker()
                with self.assertRaises(worker.MacRouteBlocked):
                    worker.advance_story_phase(self.project, self.job, 2)
                # Even a stale watcher that believes it holds the outer
                # reservation must acquire a fresh lock on the writer.
                self.assert_no_stale_publication()
                self.read.assert_not_called()
                self.assertEqual(self.sql("""select story_phase, completed_at from private.personality_jobs
                                             where user_id=$1""", [str(self.cloud)]),
                                 [dict(story_phase=1, completed_at=None)])

    def test_writer_and_route_trigger_lock_the_same_owner_in_conflicting_modes(self):
        # PGlite is single-session. Inspect real transaction locks, including
        # their release on rollback, without claiming a simultaneous writer.
        locks = """select database, classid, objid, objsubid, mode from pg_locks
                   where locktype='advisory' and granted"""
        with self.publication():
            writer, = self.sql(locks)
            self.assertEqual(writer.pop("mode"), "ShareLock")
        self.assertEqual(self.sql(locks), [])
        with self.transaction(force_rollback=True):
            self.assign()
            route, = self.sql(locks)
            self.assertEqual(route.pop("mode"), "ExclusiveLock")
            self.assertEqual(route, writer)
        self.assertEqual(self.sql(locks), [])
        self.assertIn(self.cloud, fleet.discover(self))

    def test_in_flight_route_assignment_denies_both_marker_and_stale_receipt(self):
        # Inject only the lock contention outcome. The new route is still
        # invisible, so a writer depending on a route-table read would fail.
        execute = self.execute
        denied = []

        def busy(query, params=()):
            if "pg_try_advisory_xact_lock_shared" in query:
                denied.append(params)
                return Rows([(False,)])
            return execute(query, params)

        with patch.object(self, "execute", side_effect=busy):
            with self.assertRaises(worker.MacRouteBlocked):
                self.project.validate_marker()
            self.assert_no_stale_publication()
        self.read.assert_not_called()
        self.assertEqual(denied, [(self.cloud,), (self.cloud,)])
        self.assertIn(self.cloud, fleet.discover(self))
