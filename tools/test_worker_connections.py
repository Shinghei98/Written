"""Only synthetic sockets and owner scopes. No live service or model calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, call, patch
from uuid import uuid4

import personality_worker as worker


class Connections(TestCase):
    def setUp(self):
        def connect(project):
            db = MagicMock(closed=False, autocommit=False)
            db.info.transaction_status = worker.psycopg.pq.TransactionStatus.IDLE
            def execute(sql, *args):
                cursor = MagicMock()
                cursor.fetchone.return_value = (False, False) if "to_regclass" in sql else (True,)
                return cursor
            db.execute.side_effect = execute
            return db
        self.connect = self.enterContext(patch.object(worker, "database", side_effect=connect))
        self.owner = self.project()

    def project(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        worker.ex._save(root/"scope.json", dict(owner_id=str(uuid4()), project="x"*20))
        worker.ex._save(root/"owner.key", b"q"*32)
        return worker.Project(root)

    def test_sockets_are_reused_only_in_one_owner_and_one_watch(self):
        p, other = self.owner, self.project()
        with p.reuse_connections(), p.mac_job(), other.reuse_connections(), other.mac_job():
            with p.connection() as first:
                pass
            first.transaction.return_value.__exit__.assert_called_once()
            with other.connection() as separate:
                self.assertIsNot(first, separate)
            with p.connection(write=True, rollback=True) as second:
                self.assertIs(second, first)
            self.assertEqual(first.transaction.call_args_list,
                             [call(force_rollback=False), call(force_rollback=True)])
            self.assertEqual(first.pipeline.call_count, 2)
            sql = [c.args[0] for c in first.execute.call_args_list]
            self.assertEqual(sum("repeatable read, read only" in s for s in sql), 1)
            self.assertEqual(sql.count("set local time zone 'UTC'"), 2)
            self.assertEqual(sql.count("set local lock_timeout = '5s'"), 2)
            first.close.assert_not_called()
        first.close.assert_called_once()
        separate.close.assert_called_once()
        with p.connection() as standalone:
            self.assertIsNot(standalone, first)
        standalone.close.assert_called_once()

    def test_concurrent_borrows_are_exclusive_and_idle_count_is_bounded(self):
        p = self.owner
        with p.reuse_connections(), p.mac_job():
            with p.connection() as a, p.connection() as b, p.connection(write=True) as c:
                self.assertEqual(len({a,b,c}), 3)
                self.assertNotIn(p._route_db, (a, b, c))
            a.close.assert_called_once()
            b.close.assert_not_called()
            c.close.assert_not_called()
            with p.connection() as again:
                self.assertIs(again, b)
        self.assertEqual(self.connect.call_count, 4)  # Includes the single active owner reservation.
        for db in (a,b,c):
            db.close.assert_called_once()

    def test_failed_write_discarded_without_replaying_it(self):
        p = self.owner
        with p.reuse_connections():
            with self.assertRaises(worker.NotReady), p.connection(write=True) as failed:
                raise worker.NotReady("stale import")
            failed.close.assert_called_once()
            self.assertEqual(self.connect.call_count, 1)
            with p.connection() as fresh:
                self.assertIsNot(failed, fresh)
                fresh.info.transaction_status = worker.psycopg.pq.TransactionStatus.INERROR
            fresh.close.assert_called_once()
            with p.connection() as clean:
                self.assertIsNot(fresh, clean)

    def test_expire_idle_sockets_before_reuse(self):
        p = self.owner
        with p.reuse_connections(), patch.object(worker.time, "monotonic", return_value=1) as timer:
            with p.connection() as db:
                pass
            timer.return_value = 62
            with p.connection() as current:
                self.assertIsNot(current, db)
                db.close.assert_called_once()
