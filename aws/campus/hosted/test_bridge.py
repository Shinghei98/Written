"""Offline bridge tests using production profile receipts, generated PNGs and a fake pooler."""
from contextlib import nullcontext, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image
import staging_art
import bridge


def png(task):
    img = Image.new("RGBA", staging_art._SIZES[task])
    img.paste((100, 20, 0, 255), staging_art.portable.PAPER if task == "origin" else (12, 12, 480, 480))
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class Bridge(TestCase):
    def setUp(self):
        self.owner, self.reply, self.token, self.job = (uuid4() for _ in range(4))
        self.rows = bridge.campus_profile.records(self.owner, self.reply)
        self.enterContext(patch.dict(os.environ, dict(
            WRITTEN_TEST_PROJECT="x"*20, WRITTEN_TEST_HOST="aws-0-us-east-1.pooler.supabase.com",
            WRITTEN_TEST_PASSWORD="test-password", WRITTEN_TEST_JOB=str(self.job)), clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(bridge.os, "umask"))
        self.signal = self.enterContext(patch.object(bridge, "signal"))
        self.db = Mock()
        self.connect = self.enterContext(patch.object(bridge.psycopg, "connect", return_value=nullcontext(self.db)))
        claim = Mock()
        claim.fetchall.return_value = [(self.owner, self.reply, self.rows, self.token)]
        self.final = Mock()
        self.final.fetchone.return_value = (False,)
        accepted = Mock()
        accepted.fetchone.return_value = (True,)
        self.db.execute.side_effect = [claim, accepted, self.final]
        self.local = self.enterContext(patch.object(bridge.rehearse, "postgres", return_value=nullcontext("local")))
        self.pipeline = self.enterContext(patch.object(bridge.rehearse, "pipeline", side_effect=self.exercise))

    def exercise(self, dsn, live, remote):
        self.assertNotIn("WRITTEN_TEST_PASSWORD", os.environ)
        self.assertFalse(live)
        self.assertEqual(self.db.commit.call_count, 1)
        self.assertEqual(remote.records(str(self.owner), self.reply), self.rows)
        report = bridge.campus_profile.run(owner_id=self.owner, import_id=self.reply)
        remote.profile(report)
        claim, = report["claims"]
        item = {k: claim[k] for k in ("id", "kind", "label", "reason", "confidence")}
        item["evidence_count"] = len(claim["evidence"])
        remote.capture(dict(ready=True, unavailable=False, items=[item]), png("origin"), png("pet"))
        return dict(signedClaimsReadBack=True, completedLeaseRetired=True)

    def check(self, expected, step):
        with redirect_stdout(StringIO()) as logs:
            self.assertEqual(bridge.main([]), expected)
        line = logs.getvalue()
        for value in ("test-password", str(self.owner), str(self.token), "chess", str(self.reply), str(self.job)):
            self.assertNotIn(value, line)
        self.assertEqual(json.loads(line)["step"], step)
        self.assertEqual([c.args for c in self.signal.alarm.call_args_list], [(240,), (0,)])

    def test_success_and_replay(self):
        self.check(0, "replay")
        args = self.connect.call_args.kwargs
        self.assertEqual(args["sslmode"], "verify-full")
        self.assertEqual(args["sslrootcert"], str(bridge.CA))
        self.assertTrue(bridge.CA.is_file())
        self.assertEqual((args["port"], args["dbname"], args["user"]), (5432, "postgres", "written_campus_runner."+"x"*20))
        claim, publish, replay = self.db.execute.call_args_list
        self.assertEqual(claim.args, (bridge.CLAIM, (self.job,)))
        self.assertEqual(publish, replay)
        self.assertEqual(publish.args[1][:2], (self.job, self.token))
        self.assertEqual([len(p.obj) for p in publish.args[1][3:6]], [1, 1, 1])
        self.assertEqual(self.db.commit.call_count, 2)

    def test_unexpected_host_rejected_before_connection(self):
        os.environ["WRITTEN_TEST_HOST"] += ".invalid"
        self.check(1, "connect")
        self.connect.assert_not_called()

    def test_changed_records_do_not_start_local_db(self):
        self.rows[0]["detail"] = "other"
        self.check(1, "claim")
        self.local.assert_not_called()
        self.db.commit.assert_not_called()

    def test_duplicate_accepted_is_failure(self):
        self.final.fetchone.return_value = (True,)
        self.check(1, "replay")

    def test_exception_is_never_printed_or_published(self):
        self.pipeline.side_effect = RuntimeError("test-password")
        self.check(1, "pipeline")
        self.assertEqual(self.db.execute.call_count, 1)
