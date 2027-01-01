"""Local-only packaging and disposable PostgreSQL checks for student install."""
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import tomllib
from unittest import TestCase, skipUnless
from unittest.mock import patch

import student_bootstrap as student


class Packaging(TestCase):
    def test_historical_account_backfills_are_local_only(self):
        backfills = {307, 311, 312, 313, 314, 315, 317, 319, 336, 339, 343, 344, 345,
                     351, 352, 354, 358, 381, 382, 383, 384, 448, 474, 475, 478}
        screened = backfills | {126, 165, 185, 192, 323, 362, 368}
        for name, body in student.package_sources():
            self.assertNotIn(student.PILOT_PROJECT.encode(), body, name)
            self.assertNotIn(student.REPLAY_PROJECT.encode(), body, name)
            if not name.startswith("migrations/"):
                continue
            version = int(Path(name).name[:4])
            if version in screened:
                self.assertIsNone(re.search(rb"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", body), name)
                if version in backfills:
                    self.assertEqual(body.splitlines()[-1], b"select 1;")
                elif version == 323:
                    self.assertIn(b"add column if not exists excluded_reason", body)
                    self.assertNotIn(b"from (values", body)
                screened.remove(version)
        self.assertFalse(screened)

    def test_unreviewed_history_is_rejected_before_first_sql(self):
        with patch.object(student, "HISTORY_SHA256", "0" * 64):
            with self.assertRaisesRegex(ValueError, "migration chain"):
                next(student.package_sources())

    def test_wrong_target_never_builds_or_uses_repo_link(self):
        with TemporaryDirectory() as d:
            out = Path(d).resolve() / "bundle"
            for project in (student.PILOT_PROJECT, student.REPLAY_PROJECT, "fake", "../"+"a"*17):
                with self.assertRaises(ValueError):
                    student.bundle(project, out)
            self.assertFalse(out.exists())
            with self.assertRaises(ValueError):
                student.bundle("s"*20, student.DB / "bundle")

    def test_only_clean_bundle_can_match_its_new_link(self):
        with TemporaryDirectory() as d:
            out = Path(d).resolve() / "bundle"
            project = "s"*20
            digest = student.bundle(project, out)
            local = out / "supabase"
            self.assertFalse((local / ".temp").exists())
            manifest = json.loads((out / "student-manifest.json").read_text())
            self.assertEqual(manifest["project"], project)
            postflight = (out / "student-postflight.sql").read_text()
            self.assertIn(f"https://{project}.supabase.co/functions/v1/", postflight)
            self.assertNotIn("<project>", postflight)
            self.assertEqual(len(list((local / "migrations").glob("*.sql"))),
                             len(list((student.DB / "migrations").glob("*.sql"))) + 2)
            config = tomllib.loads((local / "config.toml").read_text())
            self.assertEqual(config["api"]["schemas"], ["public", "api"])
            self.assertNotIn("auth", config)
            self.assertFalse(config["db"]["seed"]["enabled"])
            with self.assertRaises(FileExistsError):
                student.bundle(project, out)
            link = local / ".temp" / "project-ref"
            link.parent.mkdir()
            link.write_text(student.PILOT_PROJECT)
            with self.assertRaisesRegex(ValueError, "different Supabase link"):
                student.bundle(project, out, check_linked=True)
            link.write_text(project)
            (link.parent / "linked-project.json").write_text(json.dumps({"ref":project}))
            pooler = link.parent / "pooler-url"
            pattern = "postgresql://postgres.{}@aws-0-us-east-1.pooler.supabase.com:5432/postgres"
            pooler.write_text(pattern.format(student.PILOT_PROJECT))
            with self.assertRaisesRegex(ValueError, "isolated US student pooler"):
                student.bundle(project, out, check_linked=True)
            pooler.write_text(pattern.format(project))
            self.assertEqual(student.bundle(project, out, check_linked=True), digest)
            extra = local / "migrations" / "9999_unexpected.sql"
            extra.write_text("select 1;")
            with self.assertRaisesRegex(ValueError, "Unreviewed file"):
                student.bundle(project, out, check_linked=True)
            extra.unlink()
            (local / "migrations" / "0552_student_sol.sql").write_text("select 1;")
            with self.assertRaisesRegex(ValueError, "Staged schema changed"):
                student.bundle(project, out, check_linked=True)


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE")=="campus-us-sol61",
            "requires disposable PGlite and the pre-upgrade US profile fixture")
class StudentInstall(TestCase):
    def test_closed_overlay(self):
        from test_pilot_art import ClosedPilot
        from test_fixture import MIGRATIONS, _part
        case = ClosedPilot()
        self.addCleanup(case.doClassCleanups)
        case.setUpClass()
        case.sql("create table storage.buckets(id text)")
        with self.assertRaisesRegex(RuntimeError, "requires a new empty database"):
            case.sql(student.EMPTY)
        case.sql(case.stage)
        case.sql((student.HERE.parent / "dispatch/pilot_art.sql").read_text())
        case.sql((student.HERE / "digital_notebook.sql").read_text())
        self.assertTrue(all(case.snapshot().values()))
        case.sql(_part(509, "create or replace function api.personality_claim_evidence(",
                       "create or replace function api.edit_personality_claim("))
        case.sql(next(MIGRATIONS.glob("0551_*.sql")).read_text())
        case.sql("begin;\n"+student.student_upgrade()+"\ncommit;")
        case.sql("begin; grant execute on function api.campus_sol_pending() to anon;")
        with self.assertRaisesRegex(RuntimeError, "Unexpected student API"):
            case.sql(student.CLOSED)
        case.sql(student.CLOSED)
