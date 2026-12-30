"""Offline private archive checks. No Xcode account, upload, signing or user data."""
from pathlib import Path
import plistlib
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import private_sol_archive as flight


class PrivateArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_private_release_is_separate_and_never_uploads_or_provisions(self):
        for simulator in (True, False):
            cmd = flight.command(self.folder, 123, simulator=simulator)
            self.assertEqual(cmd[-1], "build" if simulator else "archive")
            self.assertEqual(cmd[cmd.index("-configuration") + 1], "Release")
            self.assertIn("CURRENT_PROJECT_VERSION=123", cmd)
            self.assertIn("SWIFT_ACTIVE_COMPILATION_CONDITIONS=WRITTEN_PRIVATE_SOL", cmd)
            self.assertNotRegex(" ".join(cmd), "CAMPUS|inherited|Provisioning|exportArchive|upload")

    def test_allowlist_excludes_regular_root_and_fixtures(self):
        root = flight.transformed(Path("Written/WrittenApp.swift"),
            b"#if WRITTEN_PRIVATE_SOL\nPrivateSolGrowView()\n#else\nPushDelegate()\n#endif\n")
        self.assertNotIn(b"PushDelegate", root)
        self.assertNotIn(b"URLSession", flight.PASS_THROUGH)
        for path in ("Written/AppConfig.swift", "Written/Services/PrivateSolFixture.swift",
                     "Written/Resources/outlook_calendar_view_sample.json", "Written/Services/SyncService.swift"):
            self.assertNotIn(Path(path), flight.FILES)
        with self.assertRaises(ValueError):
            flight.transformed(Path("Written/WrittenApp.swift"), b"@main struct WrittenApp{}")

    def test_manifest_detects_added_file_and_unsafe_export(self):
        mock_files = {path: b"contents" for path in flight.FILES | {flight.EXTENSION}}
        with patch.object(flight, "OUTPUT", self.folder), patch.object(flight, "inputs", return_value=("rev", mock_files)):
            folder = flight.snapshot("1.0", 123)
        self.assertEqual(flight.verify_snapshot(folder)["build"], "123")
        opts = flight.metadata(folder / "Internal.plist")
        self.assertIs(opts["testFlightInternalTestingOnly"], True)
        self.assertIs(opts["manageAppVersionAndBuildNumber"], False)
        (folder / "source/Written/extra.txt").write_text("fixture")
        with self.assertRaisesRegex(ValueError, "Snapshot inputs changed"):
            flight.verify_snapshot(folder)
        opts["testFlightInternalTestingOnly"] = False
        (folder / "Internal.plist").write_bytes(plistlib.dumps(opts))
        with self.assertRaisesRegex(ValueError, "export settings"):
            flight.verify_snapshot(folder)

    def test_unexpected_capability_or_resource_rejected(self):
        app = self.folder / "Written.app"
        extension = app / "PlugIns/NotificationService.appex"
        extension.mkdir(parents=True)
        record = dict(build="123", version="1.0")
        for path, suffix in ((app, ""), (extension, ".NotificationService")):
            (path / "Info.plist").write_bytes(plistlib.dumps(dict(
                CFBundleIdentifier=flight.BUNDLE + suffix, CFBundleVersion=record["build"],
                CFBundleShortVersionString=record["version"], CFBundleExecutable=path.stem)))
        (app / "Written").write_bytes(b"\x00".join(flight.MARKERS))
        (extension / "NotificationService").write_bytes(b"pass-through")
        flight.verify_app(app, record)
        (app / "unrelated.png").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "resource"):
            flight.verify_app(app, record)
        (app / "Written").write_bytes(b"\x00".join(flight.MARKERS) + b".supabase.co")
        with self.assertRaisesRegex(ValueError, "capability"):
            flight.verify_app(app, record)

    def test_only_matching_acknowledgement_counts(self):
        entry = dict(adamId=flight.APP_ID, teamID=flight.TEAM, destination="upload",
                     uploadedBuildNumber="123", preparationEvent=dict(state="success"),
                     uploadEvent=dict(state="success", errors=[]))
        info = self.folder / "Info.plist"
        info.write_bytes(plistlib.dumps(dict(Distributions=[entry])))
        self.assertTrue(flight.accepted(self.folder, "123"))
        self.assertFalse(flight.accepted(self.folder, "124"))
        entry["uploadEvent"]["errors"].append("failed")
        info.write_bytes(plistlib.dumps(dict(Distributions=[entry])))
        self.assertFalse(flight.accepted(self.folder, "123"))
