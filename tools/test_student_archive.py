"""Fixture-only release checks. No Xcode, signing, credentials or Apple services."""
import plistlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, call

from tools import student_archive as release


class StudentArchive(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.archive = Path(scratch.name)
        self.app = self.archive / "Products/Applications/Written.app"
        self.extension = self.app / "PlugIns/NotificationService.appex"
        self.extension.mkdir(parents=True)
        for target, suffix in ((self.app, ""), (self.extension, ".NotificationService")):
            (target / "Info.plist").write_bytes(plistlib.dumps(dict(
                CFBundleIdentifier=release.BUNDLE + suffix, CFBundleVersion=release.VERSION,
                NSPhotoLibraryUsageDescription=release.PHOTO_NOTICE)))
        self.image = self.app / "Written"
        self.image.write_bytes(b" ".join(release.REQUIRED))

    def test_commands_have_no_upload_provisioning_or_inherited_debug_flags(self):
        release.project_check()
        for signed in (True, False):
            cmd = release.build_command(self.archive, signed=signed)
            self.assertEqual(cmd[-1], "archive")
            self.assertIn("CURRENT_PROJECT_VERSION=94", cmd)
            self.assertIn("INFOPLIST_KEY_NSPhotoLibraryUsageDescription=" + release.PHOTO_NOTICE, cmd)
            self.assertIn("SWIFT_ACTIVE_COMPILATION_CONDITIONS=WRITTEN_CAMPUS_PROFILE WRITTEN_CAMPUS_STUDENT", cmd)
            self.assertNotRegex(" ".join(cmd), "WRITTEN_INTERNAL_RECALL|inherited|Provisioning|exportArchive|upload")
            self.assertEqual("CODE_SIGNING_ALLOWED=NO" in cmd, not signed)

    def test_anchor_archive_can_sign_but_never_provisions_or_uploads(self):
        for signed in (True, False):
            cmd = release.build_command(self.archive, signed=signed, anchors=True)
            self.assertIn("INFOPLIST_KEY_NSPhotoLibraryUsageDescription=" + release.ANCHOR_PHOTO_NOTICE, cmd)
            self.assertIn("CURRENT_PROJECT_VERSION=94", cmd)
            self.assertEqual("CODE_SIGNING_ALLOWED=NO" in cmd, not signed)
            self.assertIn(f"SWIFT_ACTIVE_COMPILATION_CONDITIONS={release.FLAGS} WRITTEN_CAMPUS_ANCHORS", cmd)
            self.assertNotRegex(" ".join(cmd), "WRITTEN_INTERNAL_RECALL|inherited|Provisioning|exportArchive|upload")
        with patch("sys.argv", ["student_archive", "--archive", "--anchors"]), \
             patch.object(release.subprocess, "check_output", return_value=b" M Written/Example.swift"), \
             patch.object(release.subprocess, "run") as run, self.assertRaisesRegex(ValueError, "pending"):
            release.main()
        run.assert_not_called()

    def test_excludes_staging_replay_resources(self):
        for name in ("GrowSamples.json", "local-grow-v1.json"):
            path = self.app / name
            path.write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "staging replay"):
                release.verify_archive(self.archive, signed=False)
            path.unlink()

    def test_photo_review_permission_and_contract_match_the_timed_device_pass(self):
        for phrase in ("random order", "on your iPhone", "30 seconds", "label counts", "private US storage"):
            self.assertIn(phrase, release.ANCHOR_PHOTO_NOTICE)
        self.assertNotRegex(release.ANCHOR_PHOTO_NOTICE, r"\d+ (random )?photos")
        self.assertIn(b"campus-photo-anchors-us-v2", release.ANCHOR_ROUTE)
        self.assertIn(b"campus-photo-anchors-us-v1", release.FORBIDDEN)
        self.assertIn(b"campus.photos.uploadForProfile", release.ANCHOR_ROUTE)

    def test_anchor_archive_requires_exactly_its_own_route(self):
        markers = release.COMMON + release.ANCHOR_ROUTE
        self.image.write_bytes(b" ".join(markers))
        path = self.app / "Info.plist"
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "photo permission notice"):
            release.verify_archive(self.archive, signed=False, anchors=True)
        info = plistlib.loads(original)
        info["NSPhotoLibraryUsageDescription"] = release.ANCHOR_PHOTO_NOTICE
        path.write_bytes(plistlib.dumps(info))
        release.verify_archive(self.archive, signed=False, anchors=True)
        with patch.object(release, "verify_signature") as verify:
            release.verify_archive(self.archive, signed=True, anchors=True)
            self.assertEqual(verify.call_args_list, [call(self.app, release.BUNDLE),
                                                    call(self.extension, release.BUNDLE + ".NotificationService")])
        for removed in markers:
            self.image.write_bytes(b" ".join(x for x in markers if x != removed))
            with self.assertRaisesRegex(ValueError, "Missing"):
                release.verify_archive(self.archive, signed=False, anchors=True)
        for forbidden in release.PROFILE_ROUTE + release.FORBIDDEN:
            self.image.write_bytes(b" ".join((*markers, forbidden)))
            with self.assertRaisesRegex(ValueError, "Forbidden"):
                release.verify_archive(self.archive, signed=False, anchors=True)
        path.write_bytes(original)
        for forbidden in release.ANCHOR_ROUTE:
            self.image.write_bytes(b" ".join((*release.REQUIRED, forbidden)))
            with self.assertRaisesRegex(ValueError, "Forbidden"):
                release.verify_archive(self.archive, signed=False)

    def test_rejects_legacy_all_photos_permission_notice(self):
        path = self.app / "Info.plist"
        info = plistlib.loads(path.read_bytes())
        info["NSPhotoLibraryUsageDescription"] = "Allow upload of all photos"
        path.write_bytes(plistlib.dumps(info))
        with self.assertRaisesRegex(ValueError, "photo permission notice"):
            release.verify_archive(self.archive, signed=False)

    def test_archive_needs_both_signatures(self):
        with patch.object(release, "verify_signature") as verify:
            release.verify_archive(self.archive, signed=False)
            verify.assert_not_called()
            release.verify_archive(self.archive, signed=True)
            self.assertEqual(verify.call_args_list, [call(self.app, release.BUNDLE),
                                                    call(self.extension, release.BUNDLE + ".NotificationService")])

    def test_forbidden_or_missing_capability(self):
        for forbidden in release.FORBIDDEN:
            self.image.write_bytes(b" ".join((*release.REQUIRED, forbidden)))
            with self.assertRaisesRegex(ValueError, "Forbidden"):
                release.verify_archive(self.archive, signed=False)
        for missing in release.REQUIRED:
            self.image.write_bytes(b" ".join(x for x in release.REQUIRED if x != missing))
            with self.assertRaisesRegex(ValueError, "Missing"):
                release.verify_archive(self.archive, signed=False)

    def test_reviewer_or_replay_values_in_release(self):
        path = self.app / "Info.plist"
        info = plistlib.loads(path.read_bytes())
        for key in ("WrittenXNativeClientID", "WrittenReviewerCode", "WrittenReviewerPhone"):
            path.write_bytes(plistlib.dumps({**info, key: "fixture"}))
            with self.assertRaisesRegex(ValueError, "Reviewer"):
                release.verify_archive(self.archive, signed=False)

    def test_reject_mismatched_version(self):
        for target in (self.app, self.extension):
            with self.subTest(target=target.name):
                path = target / "Info.plist"
                original = path.read_bytes()
                info = plistlib.loads(original)
                path.write_bytes(plistlib.dumps({**info, "CFBundleVersion": "93"}))
                with self.assertRaisesRegex(ValueError, "version"):
                    release.verify_archive(self.archive, signed=False)
                path.write_bytes(original)

    def test_reject_bad_entitlements(self):
        with patch.object(release.subprocess, "run"), patch.object(release.subprocess, "check_output") as read:
            entitlements = {"com.apple.developer.team-identifier": release.TEAM,
                            "application-identifier": release.TEAM + "." + release.BUNDLE}
            read.return_value = plistlib.dumps(entitlements)
            with self.assertRaisesRegex(ValueError, "APNs"):
                release.verify_signature(self.app, release.BUNDLE)
            read.return_value = plistlib.dumps({**entitlements, "aps-environment": "development"})
            release.verify_signature(self.app, release.BUNDLE)
            with self.assertRaisesRegex(ValueError, "identity"):
                release.verify_signature(self.extension, release.BUNDLE + ".NotificationService")


if __name__ == "__main__":
    unittest.main()
