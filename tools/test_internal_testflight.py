"""Offline Mac checks. Only fixture executables can occupy the Xcode and signing paths."""
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


@unittest.skipUnless(sys.platform == "darwin", "requires the macOS plist tools")
class InternalRelease(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for tool in ("dirname", "awk", "sort", "plutil", "mktemp", "tail", "tee"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        (self.bin / "python3").symlink_to(sys.executable)
        self.stub("git", 'if [ "$1" = rev-parse ]; then echo fixture; fi')
        self.stub("codesign", 'echo "$@" >> "$TMPDIR/signatures"')
        self.stub("xcodebuild", """
if [ "$1" = -exportArchive ]; then
    echo "Unexpected export" >&2
    exit 1
fi
printf '%s\\n' "$@" > "$TMPDIR/arguments"
while [ "$1" != -archivePath ]; do shift; done
/bin/cp -R "$TMPDIR/archive" "$2"
""")

    def stub(self, name, script):
        target = self.bin / name
        target.write_text("#!/bin/bash\nset -eu\n" + script + "\n")
        target.chmod(0o700)

    def archive(self, *args, version="91", extension=None, markers=None, error=None,
                embedded=("NotificationService",)):
        app = self.root / "archive/Products/Applications/Written.app"
        for name in ("", *embedded):
            target = app / "PlugIns" / (name + ".appex") if name else app
            target.mkdir(parents=True, exist_ok=True)
            info = dict(CFBundleIdentifier="com.written.datingapp" + ("." + name if name else ""),
                        CFBundleVersion=extension if name and extension else version,
                        WrittenXNativeClientID="fixture")
            (target / "Info.plist").write_bytes(plistlib.dumps(info))
        campus = ("request_campus_profile campus_profile_status revoke_campus_profile campus-profile-us-v1 "
                  "com.instagram.sharedSticker.backgroundImage")
        (app / "Written").write_text(markers or "set_grow_notification " + (
            campus if version == "91" else "request_personality_analysis"))
        script = Path(__file__).resolve().with_name("internal_testflight.sh")
        result = subprocess.run(["/bin/bash", str(script), *args, "--archive"],
                                env={"TMPDIR": str(self.root), "PATH": str(self.bin)},
                                text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, error is None, result.stdout + result.stderr)
        if error:
            self.assertIn(error, result.stderr)
            return
        command = (self.root / "arguments").read_text().splitlines()
        self.assertIn("CURRENT_PROJECT_VERSION=" + version, command)
        flags = "$(inherited) WRITTEN_INTERNAL_RECALL"
        if version == "91":
            flags += " WRITTEN_CAMPUS_PROFILE"
        self.assertIn("SWIFT_ACTIVE_COMPILATION_CONDITIONS=" + flags, command)
        self.assertEqual(len((self.root / "signatures").read_text().splitlines()), 2)
        options = plistlib.loads(next(self.root.glob("written-internal-*/ExportOptions.plist")).read_bytes())
        self.assertIs(options["testFlightInternalTestingOnly"], True)
        self.assertIs(options["manageAppVersionAndBuildNumber"], False)

    def test_existing_route(self):
        self.archive(version="89")

    def test_campus_route(self):
        self.archive("--campus")

    def test_reject_missing_notification_extension(self):
        self.archive("--campus", embedded=(), error="Unexpected embedded extensions")

    def test_reject_retired_share_extension(self):
        self.archive("--campus", embedded=("NotificationService", "ShareToWritten"),
                     error="Unexpected embedded extensions")

    def test_reject_stale_extension(self):
        self.archive("--campus", extension="89", error="Unexpected bundle or version")

    def test_reject_legacy_request_in_campus_binary(self):
        self.archive("--campus", markers="set_grow_notification request_personality_analysis "
                     "request_campus_profile campus_profile_status revoke_campus_profile campus-profile-us-v1",
                     error="Unexpected Personality route")

    def test_reject_campus_request_in_legacy_binary(self):
        self.archive(version="89", markers="set_grow_notification request_personality_analysis "
                     "request_campus_profile", error="Unexpected Personality route")

    def test_reject_campus_order_entry(self):
        self.archive("--campus", markers="set_grow_notification request_campus_profile campus_profile_status "
                     "revoke_campus_profile campus-profile-us-v1 com.instagram.sharedSticker.backgroundImage "
                     "sticker_share_checkout", error="order or prepared sticker path")

    def test_reject_missing_story_handoff(self):
        self.archive("--campus", markers="set_grow_notification request_campus_profile campus_profile_status "
                     "revoke_campus_profile campus-profile-us-v1", error="missing the Story handoff")

    def test_reject_missing_withdrawal_support(self):
        self.archive("--campus", markers="set_grow_notification request_campus_profile "
                     "campus_profile_status campus-profile-us-v1", error="Missing Grow or campus")


if __name__ == "__main__":
    unittest.main()
