"""Offline tests. WRITTEN_PGLITE and WRITTEN_STUDENT_FIXTURE enable the SQL replay.

Use a PGlite dumpDataDir tar after the clean application migrations and
before installing any campus overlays. All test statements run in memory.
"""
import json
import os
from pathlib import Path
import plistlib
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import student_session as session


class Session(TestCase):
    def setUp(self):
        self.target = dict(project=session.dispatcher.PILOT_PROJECT, pool_id=str(uuid4()),
                           max_active=2, max_minutes=60)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name) / "Written.xcarchive"
        self.archive.mkdir()
        self.receipt = dict(teamID=session.installer.student.TEAM, adamId=session.apple.APP_ID,
                            uploadedBuildNumber=session.installer.student.SOL_VERSION, destination="upload",
                            preparationEvent=dict(state="success"), uploadEvent=dict(state="success"))
        self.product = dict(Team=self.receipt["teamID"], CFBundleVersion=self.receipt["uploadedBuildNumber"])
        self.metadata = dict(ApplicationProperties=self.product, Distributions=[self.receipt])
        # Production runs Apple's native codesign and symbol checks on a real xcarchive.
        signer = patch.object(session.installer, "verify_product", return_value=self.product)
        self.addCleanup(signer.stop)
        self.signed = signer.start()

    def render(self, **kwargs):
        (self.archive / "Info.plist").write_bytes(plistlib.dumps(self.metadata))
        return session.render(self.target, self.archive, **kwargs)

    def test_upload_required(self):
        for invalid in (dict(teamID="wrong"), dict(adamId="wrong"), dict(uploadedBuildNumber="97"),
                        dict(destination="export"), dict(preparationEvent=dict(state="pending")),
                        dict(uploadEvent=dict(state="success", errors=["failed"]))):
            self.metadata["Distributions"] = [self.receipt | invalid]
            with self.assertRaisesRegex(ValueError, "acknowledgement"):
                self.render(apply=True)
        self.metadata["Distributions"] = []
        with self.assertRaisesRegex(ValueError, "acknowledgement"):
            self.render(apply=True)
        self.signed.assert_not_called()
        self.metadata["Distributions"] = [self.receipt]
        self.signed.return_value = self.product | dict(CFBundleVersion="97")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.render(apply=True)

    def test_student_writes_only(self):
        self.assertTrue(self.render().endswith("rollback;"))
        for sql in (self.render(apply=True), session.retire(self.target, apply=True)):
            self.assertTrue(sql.endswith("commit;"))
            self.assertNotRegex(sql.lower(), r"\b(?:update|insert into|delete from|lock table|alter table)\s+(?!student_private\.)\w")
            self.assertNotRegex(sql.lower(), r"alter role (?!written_student_job)")
            self.assertNotRegex(sql.lower(), r"alter role [^;]*password")
            self.assertNotIn("collaborators", sql.lower())
            self.assertNotIn("insert into student_private.campus_profile_routes", sql.lower())
            self.assertNotIn("token_sha", sql.lower())

    def test_bad_configuration(self):
        for bad in (dict(project="a"*20), dict(pool_id=None), dict(pool_id=str(uuid4())+";"),
                    dict(pool_id="00000000-0000-0000-0000-000000000000"),
                    dict(max_active=0), dict(max_active=True), dict(max_minutes=500)):
            with self.assertRaises(ValueError):
                session.render(self.target | bad, self.archive, apply=True)
        with self.assertRaises(ValueError):
            self.render(apply="false")

    def test_continuous_requires_exact_upload_and_keeps_existing_ledger(self):
        (self.archive / "Info.plist").write_bytes(plistlib.dumps(
            self.metadata | dict(Distributions=[self.receipt | dict(uploadedBuildNumber="97")])))
        with self.assertRaisesRegex(ValueError, "acknowledgement"):
            session.continuous(self.target, self.archive, apply=True)
        self.signed.assert_not_called()
        (self.archive / "Info.plist").write_bytes(plistlib.dumps(self.metadata))
        sql = session.continuous(self.target, self.archive)
        self.assertTrue(sql.endswith("rollback;"))
        self.assertEqual(sql.removesuffix("rollback;") + "commit;",
                         session.continuous(self.target, self.archive, apply=True))
        self.assertNotRegex(sql.lower(), r"\balter role (?!written_student_job)")
        self.assertNotRegex(sql.lower(), r"(?:insert into|delete from|truncate) student_private\.inference_")
        self.assertNotRegex(sql.lower(), r"(?:insert into|update|delete from|alter table) (?:private|public|api)\.")
        self.assertNotRegex(sql.lower(), r"\b(?:committed|ceiling)\s*[:]?=(?![=])\s*0\b")

    @skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_STUDENT_FIXTURE"),
                "set local PGlite module and unpopulated application tar")
    def test_open_drain_and_retire(self):
        prefix = (session.HERE / "student_replay.mjs").read_text().split(
            "const db = new PGlite({extensions});")[0]
        node = prefix + r"""
import {strict as assert} from "node:assert";
import {openAsBlob} from "node:fs";
import {testStudentOverlay} from "./aws/campus/profile/test_student_overlay.mjs";
const dir = "aws/campus/profile/";
const fixtures = JSON.parse(readFileSync(0,"utf8"));
const db = new PGlite({extensions,loadDataDir:await openAsBlob(process.env.WRITTEN_STUDENT_FIXTURE)});
const run = sql => db.exec(sql);
const check = async sql => assert.equal((await db.query(sql)).rows[0].ok,true);
async function reject(sql, pattern) {
    await assert.rejects(run(sql), pattern);
    await run("rollback");
}
try {
    await run("set search_path=public,extensions");
    await testStudentOverlay(db);
    await reject(fixtures.open,/unused student event/);
    await run(`insert into student_private.campus_profile_dispatch(token_sha,pipeline,enabled_until,remaining)
            values(sha256(convert_to(repeat('a',64),'UTF8')),'campus-us-sol-breadth',now(),0)`);
    await run("grant written_profile_worker to written_student_job");
    await reject(fixtures.open,/grants or closed status/);
    await run("revoke written_profile_worker from written_student_job");
    await run("alter table student_private.campus_anchors disable trigger reserve_student_inference");
    await reject(fixtures.open,/Missing student inference guards/);
    await run("alter table student_private.campus_anchors enable trigger reserve_student_inference");
    await run("alter table student_private.inference_window alter column ceiling set default 1000");
    await reject(fixtures.open,/ceiling mismatch/);
    await run("alter table student_private.inference_window alter column ceiling set default 20000000");
    await run(fixtures.dry);
    await check(`select not exists(select from student_private.campus_profile_pool)
            and not exists(select from student_private.inference_window)
            and not (select rolcanlogin from pg_roles where rolname='written_student_job') ok`);
    await run(fixtures.open);
    await reject(fixtures.open,/grants or closed status/);
    await reject(fixtures.retire,/Expected expired student event/);
    await run(readFileSync(dir+"test_student_session.sql","utf8"));
    await run(`update student_private.campus_profile_pool set prewarm_at=prewarm_at-interval '3 hours',
                opens_at=opens_at-interval '3 hours',closes_at=closes_at-interval '3 hours';
            update student_private.campus_nova_rehearsal set starts=starts-interval '3 hours',
                ends=ends-interval '3 hours';
            update student_private.inference_window set opens_at=opens_at-interval '3 hours',
                closes_at=closes_at-interval '3 hours'`);
    await run(fixtures.retire);
    await check(`select not (select rolcanlogin from pg_roles where rolname='written_student_job')
            and not exists(select from student_private.campus_spend_month where enabled)
            and not exists(select from student_private.campus_profile_pool where not paused)
            and not exists(select from student_private.campus_profile_dispatch where remaining>0)
            and not exists(select from student_private.campus_nova_rehearsal where enabled) ok`);
    await reject(fixtures.open,/unused student event/);
} catch(e) {
    console.error(e.message,e.where||"");
    process.exitCode=1;
} finally { await db.close(); }
"""
        fixtures = dict(open=self.render(apply=True), dry=self.render(),
                        retire=session.retire(self.target, apply=True))
        subprocess.run(["node", "--input-type=module", "-e", node],
                       input=json.dumps(fixtures), text=True, cwd=session.HERE.parents[2],
                       timeout=125, check=True)
