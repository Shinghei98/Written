"""Offline automatic pilot routing. All accounts, storage and query results are synthetic."""
import json
from pathlib import Path
import plistlib
import tempfile
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import internal_testers as fleet
import personality_worker as worker


class Pilot(TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.a, self.b = uuid4(), uuid4()
        worker.ex._save(root/"scope.json", dict(owner_id=str(self.a), project="x"*20))
        worker.ex._save(root/"owner.key", b"t"*32)
        self.base = worker.Project(root)
        self.db = MagicMock()
        self.db.execute.return_value.fetchone.return_value = (False, False)
        self.connect = self.enterContext(patch.object(worker, "database"))
        self.connect.return_value.closed = False
        def query(sql, *params):
            cursor = MagicMock()
            cursor.fetchone.return_value = (False, False) if "to_regclass" in sql else (True,)
            return cursor
        self.connect.return_value.execute.side_effect = query
        self.enterContext(patch.object(worker, "log"))

    def test_fleet_preflight_blocks_old_selection_before_enumerating_testers(self):
        with patch.object(fleet,"discover") as discover:
            db = self.connect.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = ("legacy",)
            with self.assertRaises(worker.NotReady):
                fleet.verify(self.base)
            discover.assert_not_called()

    def test_public_names_are_shared_but_response_caches_are_owner_scoped(self):
        tester = self.participant(self.b, "v1")
        first, second = self.base.session(), tester.session()
        with patch.object(worker, "published_names") as directory:
            self.assertIs(self.base.name_directory, tester.name_directory)
            self.assertEqual([call.args for call in directory.call_args_list], [(self.base.project,)] * 2)
        self.assertNotEqual(first.root, second.root)
        self.assertNotEqual(first.key, second.key)

    def discover(self, *rows):
        self.db.execute.return_value.fetchall.return_value = [(owner, version, str(owner)) for owner, version in rows]
        return fleet.discover(self.db)

    def participant(self, owner, version="marker-v1"):
        return fleet.Tester(self.base, owner, (version, str(owner)))

    def test_new_storage_generation_retires_the_previous_watcher(self):
        team = fleet.Fleet(self.base)
        root = f"{self.b}/{uuid4()}"
        with patch.object(fleet.threading, "Thread") as thread:
            team.reconcile(self.discover((self.b, "same")))
            old = team.running[self.b][0]
            self.db.execute.return_value.fetchall.return_value = [(self.b, "same", root)]
            replacement = fleet.discover(self.db)
            self.db.execute.return_value.fetchone.return_value = replacement[self.b]
            with old.mac_job(), self.assertRaises(worker.NotReady):
                old.confirm(self.db)
            thread.return_value.is_alive.return_value = False
            team.reconcile(replacement)
            self.assertTrue(old.stop.is_set())
            self.assertEqual(team.running[self.b][0].storage.root, root)

    def test_only_an_explicit_current_pending_job_can_start_a_watcher(self):
        team = fleet.Fleet(self.base)
        with patch.object(fleet.threading, "Thread") as thread:
            team.reconcile(self.discover())
            thread.assert_not_called()
        query = "".join(self.db.execute.call_args.args[0].lower().split())
        for clause in ("fromprivate.personality_jobsj", "o.owner_id=j.user_id::text",
                       "o.name=j.user_id::text||'/internal-import.json'",
                       "o.bucket_id='library-photos'", "j.completed_atisnull", "j.ready_at<=now()",
                       "j.revision=(selects.input_revisionfromprivate.active_personality_input(j.user_id,j.import_id)s)"):
            self.assertIn(clause, query)
        self.assertNotIn("connected_at", query)
        self.assertFalse(list(self.base.root.glob("automatic-pilot-*.json")))

    def test_discovery_rejects_unbound_or_ambiguous_markers(self):
        for rows in ([(UUID(int=0), "v1")], [(self.a, None)],
                     [(self.a, "v1"), (self.a, "v2")]):
            with self.subTest(rows=rows), self.assertRaises(worker.NotReady):
                self.discover(*rows)

    def test_distinct_requested_jobs_use_one_watcher_each(self):
        team = fleet.Fleet(self.base)
        with patch.object(fleet.threading, "Thread") as thread:
            team.reconcile(self.discover((self.b, "v2")))
            self.assertEqual(set(team.running), {self.b})
            current = self.discover((self.b, "v2"), (self.a, "v1"))
            team.reconcile(current)
            team.reconcile(current)
            self.assertEqual(set(team.running), {self.a, self.b})
            self.assertEqual(thread.return_value.start.call_count, 2)
            tester, _ = team.running[self.a]
            self.assertEqual((tester.owner, tester.version), (self.a, "v1"))
            self.assertIs(thread.call_args.kwargs["target"], fleet.run_one)
            self.assertEqual(thread.call_args.kwargs["args"], (tester,))

    def test_preserves_primary_and_separates_two_concurrent_testers(self):
        a,b = self.participant(self.a), self.participant(self.b)
        self.assertEqual(a.root, self.base.root)
        self.assertEqual(a.cache_secret, self.base.cache_secret)
        self.assertNotEqual(a.cache_secret, b.cache_secret)
        self.assertNotEqual(a.key.read_bytes(), b.key.read_bytes())
        self.assertNotEqual(a.storage.prefix, b.storage.prefix)
        self.assertNotEqual(a.cache_root, b.cache_root)
        original_key = b.key.read_bytes()
        again = self.participant(self.b, "marker-v2")
        self.assertEqual(again.key.read_bytes(), original_key)
        self.assertEqual(again.cache_secret, b.cache_secret)
        self.assertEqual(again.cache_root, b.cache_root)
        self.assertEqual(b.key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(b.root.stat().st_mode & 0o777, 0o700)
        self.assertNotEqual(worker.job_folder(a.root, dict(import_id=str(self.a),revision="f"*64)),
                            worker.job_folder(b.root, dict(import_id=str(self.a),revision="f"*64)))

    def test_rejects_participant_folder_bound_to_another_project_or_account(self):
        scope = self.participant(self.b).root/"scope.json"
        for owner, project in ((self.b, "y"*20), (self.a, self.base.project)):
            with self.subTest(owner=owner, project=project):
                scope.write_text(json.dumps(dict(owner_id=str(owner), project=project)))
                with self.assertRaises(worker.NotReady):
                    self.participant(self.b)

    def test_start_once_and_stop_on_marker_change_or_job_completion(self):
        team = fleet.Fleet(self.base)
        active = self.discover((self.b, "v1"))
        with patch.object(fleet.threading, "Thread") as thread:
            team.reconcile(active)
            team.reconcile(active)
            thread.return_value.start.assert_called_once()
            project = team.running[self.b][0]
            self.assertFalse(project.stop.is_set())
            team.reconcile(self.discover((self.b, "v2")))
            self.assertTrue(project.stop.is_set())
            thread.return_value.start.assert_called_once()
            with self.assertRaises(worker.NotReady):
                project.check_membership()
            thread.return_value.is_alive.return_value = False
            team.reconcile(self.discover((self.b, "v2")))
            replacement, _ = team.running[self.b]
            self.assertEqual(replacement.version, "v2")
            self.assertFalse(replacement.stop.is_set())
            team.reconcile({})
            self.assertTrue(replacement.stop.is_set())
            self.assertEqual(team.running, {})

    def test_removed_tester_stops_even_inside_dispatch_lease(self):
        team = fleet.Fleet(self.base)
        with patch.object(fleet.threading, "Thread"):
            team.reconcile(self.discover((self.a, "a"), (self.b, "b")))
        a, _ = team.running[self.a]
        b, _ = team.running[self.b]
        job = {"ready": 1}
        with patch.object(b, "connection"), patch.object(b, "pending", return_value=job) as pending, \
                patch.object(worker.time, "monotonic", return_value=10):
            guard = worker.send_guard(b, job)
            guard()
            team.reconcile(self.discover((self.a, "a")))
            with self.assertRaises(worker.NotReady):
                guard()
            pending.assert_called_once()
            a.check_membership()

    def test_only_current_internal_private_evaluation_markers_pass(self):
        b = self.participant(self.b)
        marker = dict(owner_id=str(self.b), schema="written-internal-import-v1", build="76",
                      purpose="private_profile_evaluation")
        with patch.object(b.storage, "read") as read:
            for build in ("76", "81"):
                read.return_value = json.dumps(dict(marker, build=build)).encode()
                b.validate_marker()
                read.assert_called_with("internal-import.json")
            for invalid in (None, [], {}, dict(marker, owner_id=str(self.a)),
                            dict(marker, schema="other"), dict(marker, purpose="training"),
                            dict(marker, build="75"), dict(marker, build=76),
                            dict(marker, build="76beta"), dict(marker, active=False)):
                with self.subTest(invalid=invalid), self.assertRaises((ValueError, worker.NotReady)):
                    read.return_value = json.dumps(invalid).encode()
                    b.validate_marker()

    def test_only_a_valid_marker_can_start_the_worker(self):
        b = self.participant(self.b)
        with patch.object(b.storage, "read", return_value=b"{") as read, patch.object(worker, "watch") as watch:
            fleet.run_one(b)
            watch.assert_not_called()
            read.return_value = json.dumps(dict(owner_id=str(self.b), schema=fleet.IMPORT_SCHEMA,
                                                build="76", purpose="private_profile_evaluation")).encode()
            fleet.run_one(b)
            watch.assert_called_once_with(b, stop=b.stop)

    def test_withdrawn_or_replaced_marker_blocks_job_lookup(self):
        b = self.participant(self.b)
        for row in (None, ("marker-v2",)):
            with self.subTest(row=row):
                self.db.reset_mock()
                self.db.execute.return_value.fetchone.return_value = row
                with b.mac_job(), self.assertRaises(worker.NotReady):
                    b.pending(self.db)
                self.db.execute.assert_called_once()

    def test_withdrawal_during_write_aborts_before_commit(self):
        b = self.participant(self.b)
        self.db.execute.return_value.fetchone.side_effect = [b.marker, None]
        with b.mac_job(), patch.object(worker.Project, "connection") as connection:
            transaction = connection.return_value
            transaction.__enter__.return_value = self.db
            with self.assertRaises(worker.NotReady):
                with b.connection(write=True) as db:
                    self.assertIs(db, self.db)
                    self.assertEqual(db.execute.call_count, 1)
            self.assertEqual(self.db.execute.call_count, 2)
            self.assertIs(transaction.__exit__.call_args.args[0], worker.NotReady)

    def test_handoff_after_discovery_does_not_read_or_permanently_reject_a_marker(self):
        b = self.participant(self.b)
        db = self.connect.return_value
        self.assertEqual(self.discover((self.b, b.version)), {self.b: b.marker})
        db.execute.side_effect = None
        db.execute.return_value.fetchone.side_effect = [(True,), (True, False), (False,)]
        with patch.object(b.storage, "read") as read, patch.object(worker, "watch") as watch:
            fleet.run_one(b)
            read.assert_not_called()
            watch.assert_not_called()
        self.assertFalse(b.invalid_marker)
        self.assertEqual(db.execute.call_args.args[1], (self.b,))
        self.assertIn("from private.campus_profile_routes", db.execute.call_args.args[0])
        self.assertIs(db.transaction.return_value.__exit__.call_args.args[0], worker.MacRouteBlocked)

    def test_standalone_and_fleet_reject_owner_before_any_processing_or_writes(self):
        b = self.participant(self.b)
        db = self.connect.return_value
        db.execute.side_effect = None
        db.execute.return_value.fetchone.return_value = (False,)  # Concurrent exclusive route lock.
        job = dict(import_id=str(uuid4()), revision="d"*64)
        for project in (self.base, b):
            blocked = [
                lambda: worker.drain(project),
                lambda: worker.drain(project, check_only=True),
                lambda: project.pending(db),
                lambda: project.download(project.root/"unreachable", worker.ex.IMPORT),
                lambda: project.verifier.read(job=job),
                lambda: worker.verify_sample(project, project.root, sources=[], images={}, since="today"),
                lambda: worker.advance_story_phase(project, job, 2),
            ]
            for attempt in blocked:
                db.execute.reset_mock()
                with self.assertRaises(worker.MacRouteBlocked):
                    attempt()
                query, params = db.execute.call_args.args
                self.assertIn("pg_try_advisory_xact_lock_shared", query)
                self.assertIn("%s::uuid::text, 550", query)
                self.assertEqual(params, (project.owner,))
            with self.assertRaises(worker.MacRouteBlocked), project.connection(write=True):
                self.fail("A routed job cannot reach the publication transaction")
            self.assertIsNone(project._route_db)

    def test_lost_reservation_blocks_cached_dispatch_and_publication_does_its_own_lookup(self):
        b = self.participant(self.b)
        job = dict(import_id=str(uuid4()), revision="d"*64)
        with b.mac_job(), patch.object(b, "pending", return_value=job):
            guard = worker.send_guard(b, job)
            guard()
            db = b._route_db
            writer = MagicMock(closed=False, autocommit=False)
            writer.execute.return_value.fetchone.side_effect = [(True,), (True, False), (False,)]
            self.connect.return_value = writer
            with self.assertRaises(worker.MacRouteBlocked), b.connection(write=True):
                self.fail("The writer must recheck ownership on its own connection")
            self.assertEqual(writer.execute.call_args.args[1], (self.b,))
            db.execute.side_effect = worker.psycopg.OperationalError("simulated outage")
            with self.assertRaises(worker.psycopg.OperationalError):
                guard()
        self.assertIsNone(b._route_db)

    def test_missing_privileges_never_mean_legacy_schema(self):
        self.db.execute.return_value.fetchone.return_value = (True, True)
        with self.assertRaises(worker.MacRouteBlocked):
            fleet.discover(self.db)
        self.db.execute.side_effect = worker.psycopg.errors.InsufficientPrivilege()
        with self.assertRaises(worker.psycopg.errors.InsufficientPrivilege):
            fleet.discover(self.db)
        self.db.execute.return_value.fetchall.assert_not_called()

    def test_login_has_no_account_list_or_secrets(self):
        with patch.object(worker.shutil,"which",return_value="/usr/bin/tool"):
            plist = worker.launch_agent(self.base, script_path=fleet.__file__)
        self.assertTrue(plistlib.loads(plist)["ProgramArguments"][2].endswith("internal_testers.py"))
        self.assertNotIn(str(self.a).encode(),plist)
        self.assertNotIn(str(self.b).encode(),plist)
        self.assertNotIn(b"WRITTEN_DATABASE_URL",plist)
