"""Fixture-only release checks. No Xcode, signing, credentials or Apple services."""
import os
import plistlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, call

from tools import student_archive as release

STUDENT = dict(WRITTEN_STUDENT_PROJECT="z"*20, WRITTEN_STUDENT_PUBLISHABLE_KEY="sb_publishable_"+"x"*32)
REPLAY = "v" * 20


class WrittenBindings(unittest.TestCase):
    def test_dead_source_removal_route_still_requires_its_scoped_call(self):
        release.check_student_routes()
        source = (release.ROOT / "Written/Services/SyncService.swift").read_text()
        for bad in (source.replace("student_forget_source", "forget_source"),
                    source.replace("SyncServiceRoute.forgetSource", '"forget_source"')):
            with patch.object(Path, "read_text", return_value=bad), self.assertRaisesRegex(ValueError,"removal"):
                release.check_student_routes()

    def test_project_and_key_are_identified_without_duplicating_them(self):
        project, key, replay = release.written_bindings()
        self.assertNotEqual(project, replay)
        self.assertTrue(key.startswith("sb_publishable_"))

    def test_binding_source_must_be_unambiguous_and_independently_confirmed(self):
        app = ('static let supabaseURL = URL(string: "https://' + "a"*20 + '.supabase.co")!\n'
               'static let supabaseAnonKey = "sb_publishable_' + "k"*32 + '"\n')
        routes = 'PILOT = "' + "a"*20 + '"\nPROJECT = "' + "b"*20 + '"\n'
        for bad_app, bad_routes in ((app + app, routes), (app, routes.replace("a"*20, "c"*20)),
                                    (app, routes.replace("b"*20, "a"*20)), (app, "")):
            with patch.object(Path, "read_text", side_effect=[bad_app, bad_routes]), \
                    self.assertRaisesRegex(ValueError, "Cannot identify"):
                release.written_bindings()


class StudentArchive(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(release, "written_bindings", return_value=(*STUDENT.values(), REPLAY)))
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
            self.assertIn("CURRENT_PROJECT_VERSION=96", cmd)
            self.assertIn("INFOPLIST_KEY_NSPhotoLibraryUsageDescription=" + release.PHOTO_NOTICE, cmd)
            self.assertIn("SWIFT_ACTIVE_COMPILATION_CONDITIONS=WRITTEN_CAMPUS_PROFILE WRITTEN_CAMPUS_STUDENT", cmd)
            self.assertNotRegex(" ".join(cmd), "WRITTEN_INTERNAL_RECALL|inherited|Provisioning|exportArchive|upload")
            self.assertEqual("CODE_SIGNING_ALLOWED=NO" in cmd, not signed)

    def test_anchor_archive_can_sign_but_never_provisions_or_uploads(self):
        for signed in (True, False):
            cmd = release.build_command(self.archive, signed=signed, anchors=True)
            self.assertNotIn("WRITTEN_X_NATIVE_CLIENT_ID=", cmd)
            self.assertIn("INFOPLIST_KEY_NSPhotoLibraryUsageDescription=" + release.ANCHOR_PHOTO_NOTICE, cmd)
            self.assertIn("CURRENT_PROJECT_VERSION=96", cmd)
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

    @patch.dict(os.environ, STUDENT)
    def test_sol_is_an_explicit_student_build_with_anchors_and_no_private_pairing(self):
        for signed in (False, True):
            cmd = release.build_command(self.archive, signed=signed, sol=True)
            self.assertEqual(cmd, release.build_command(self.archive, signed=signed, sol=True, anchors=True))
            self.assertEqual(cmd[-1], "archive")
            self.assertIn("CURRENT_PROJECT_VERSION=99", cmd)
            self.assertEqual(cmd[cmd.index("-xcconfig")+1], str(self.archive.parent / "Student.xcconfig"))
            self.assertNotIn(STUDENT["WRITTEN_STUDENT_PUBLISHABLE_KEY"], " ".join(cmd))
            self.assertIn(f"SWIFT_ACTIVE_COMPILATION_CONDITIONS={release.FLAGS} "
                          "WRITTEN_CAMPUS_ANCHORS WRITTEN_STUDENT_SOL", cmd)
            self.assertIn("INFOPLIST_KEY_NSPhotoLibraryUsageDescription=" + release.SOL_PHOTO_NOTICE, cmd)
            self.assertNotIn("WRITTEN_X_NATIVE_CLIENT_ID=", cmd)
            self.assertEqual("CODE_SIGNING_ALLOWED=NO" in cmd, not signed)
            self.assertNotRegex(" ".join(cmd), "WRITTEN_PRIVATE_SOL|inherited|Provisioning|exportArchive|upload")
        with patch("sys.argv", ["student_archive", "--unsigned", "--sol"]), \
             patch.object(release.tempfile, "mkdtemp", return_value=str(self.archive)), \
             patch.object(release.subprocess, "run") as run, patch.object(release, "verify_archive") as verify:
            release.main()
            target = self.archive / "Written.xcarchive"
            self.assertEqual((self.archive / "Student.xcconfig").read_text(),
                             "".join(f"{key} = {value}\n" for key, value in STUDENT.items()))
            run.assert_called_once_with(release.build_command(target, signed=False, sol=True),
                                        cwd=release.ROOT, check=True)
            verify.assert_called_once_with(target, signed=False, anchors=True, sol=True)
        with patch("sys.argv", ["student_archive", "--archive", "--sol"]), \
             patch.object(release.subprocess, "check_output", return_value=b" M Written/Example.swift"), \
             patch.object(release.subprocess, "run") as run, self.assertRaisesRegex(ValueError, "pending"):
            release.main()
        run.assert_not_called()

    def test_sol_rejects_missing_admin_replay_and_crossed_bindings(self):
        for invalid in ({}, {"WRITTEN_STUDENT_PROJECT":"test.invalid"},
                        {"WRITTEN_STUDENT_PUBLISHABLE_KEY":"sb_secret_test"},
                        {"WRITTEN_STUDENT_PUBLISHABLE_KEY":"sb_publishable_"+"x"*32+"\nother = on"}):
            with patch.dict(os.environ, dict(STUDENT,**invalid) if invalid else {},clear=True), \
                    self.assertRaises(ValueError):
                release.student_binding()
        for invalid in (dict(WRITTEN_STUDENT_PROJECT=REPLAY),
                        dict(WRITTEN_STUDENT_PROJECT="y"*20),
                        dict(WRITTEN_STUDENT_PUBLISHABLE_KEY="sb_publishable_"+"y"*32),
                        dict(WRITTEN_STUDENT_PROJECT="y"*20,
                             WRITTEN_STUDENT_PUBLISHABLE_KEY="sb_publishable_"+"y"*32)):
            with patch.dict(os.environ, {**STUDENT, **invalid}), self.assertRaisesRegex(ValueError,"Written project"):
                release.student_binding()

    @patch.dict(os.environ, STUDENT)
    def test_sol_validates_exact_binding_and_excludes_replay_and_extension_credentials(self):
        project, key = release.student_binding()
        info = dict(WrittenStudentProject=project,WrittenStudentPublishableKey=key)
        release.verify_student_binding(self.app,info)
        for bad in ({},dict(info,WrittenStudentProject="y"*20),dict(info,WrittenStudentPublishableKey=" ")):
            with self.assertRaisesRegex(ValueError,"mismatch"):
                release.verify_student_binding(self.app,bad)
        (self.extension / "resource").write_text(REPLAY)
        with self.assertRaisesRegex(ValueError, "Replay"):
            release.verify_student_binding(self.app,info)
        for marker in (project, key, "supabase_refresh_token"):
            (self.extension / "resource").write_text(marker)
            with self.assertRaisesRegex(ValueError, "extension"):
                release.verify_student_binding(self.app,info)

    @patch.dict(os.environ, STUDENT)
    def test_sol_rejects_additional_credentials_in_packaged_resources(self):
        project, key = release.student_binding()
        info = dict(WrittenStudentProject=project, WrittenStudentPublishableKey=key)
        (self.app / "Info.plist").write_bytes(plistlib.dumps(info, fmt=plistlib.FMT_BINARY))
        release.verify_student_binding(self.app, info)
        for marker in (project, key, "sb_secret_", "sk-proj-", "sk-admin-", "BEGIN EC PRIVATE KEY",
                       "sb_publishable_" + "y" * 32, "https://" + "y" * 20 + ".supabase.co"):
            (self.app / "resource").write_text(marker)
            with self.assertRaisesRegex(ValueError, "student resource"):
                release.verify_student_binding(self.app, info)

    @patch.dict(os.environ, STUDENT)
    def test_sol_archive_keeps_student_flows_and_rejects_nova_and_private_routes(self):
        markers = release.SOL_REQUIRED
        for marker in (b"campus.joinRehearsal", b"Join the campus rehearsal", b"Join rehearsal",
                       b"Checking campus access", b"Campus access is unavailable right now.",
                       b"Join the rehearsal in Grow first.", b"testing session",
                       b"CommunicationStyleView", b"FlirtGauge",
                       b"What's your communication style?", b"Flirt level", b"Response time",
                       b"FLIRT LEVEL", b"RESPONSE TIME"):
            self.assertIn(marker, release.SOL_FORBIDDEN)
            self.assertNotIn(marker, markers)
        self.assertIn(b"campus.joinRehearsal", release.ANCHOR_ROUTE)
        self.assertIn(b"Campus access is unavailable right now.", release.COMMON)
        for marker in (b"campus-anchors-sol-us-v1", b"campus-photo-anchors-sol-us-stream-v1",
                       b"campus-anchors-sol-us-music-v1", b"campus.saved.review",
                       b"campus-sol-breadth-us-v1", b"student_campus_sol_joint", b"student_commit_campus_sol_deck",
                       b"personality.back", b"Paste & analyze", b"student_join_campus_rehearsal", b"student_campus_rehearsal_status",
                       b"student_prewarm_profile", b"student_campus_profile_status", b"student_request_campus_anchor_profile",
                       b"student_campus_corrections", b"student_campus_sol_pending"):
            self.assertIn(marker, markers)
        self.assertNotIn(b"answer_campus_anchor", markers)
        self.image.write_bytes(b" ".join(markers))
        for target in (self.app, self.extension):
            path = target / "Info.plist"
            info = plistlib.loads(path.read_bytes())
            info.update(CFBundleVersion="99")
            if target == self.app:
                info.update(WrittenStudentProject=STUDENT["WRITTEN_STUDENT_PROJECT"],
                            WrittenStudentPublishableKey=STUDENT["WRITTEN_STUDENT_PUBLISHABLE_KEY"],
                            NSPhotoLibraryUsageDescription=release.SOL_PHOTO_NOTICE,
                            WrittenXNativeClientID="public-example", NSHealthShareUsageDescription="Workouts",
                            NSLocationWhenInUseUsageDescription="Choose a city",
                            CFBundleURLTypes=[dict(CFBundleURLSchemes=["com.written.datingapp.x"])])
            path.write_bytes(plistlib.dumps(info))
            if target == self.app:
                with self.assertRaisesRegex(ValueError, "version"):
                    release.verify_archive(self.archive, signed=False, sol=True)
        release.verify_archive(self.archive, signed=False, sol=True)
        self.image.write_bytes(b" ".join(markers).replace(b"student_prewarm_profile", b""))
        with self.assertRaisesRegex(ValueError, "Missing student capability"):
            release.verify_archive(self.archive, signed=False, sol=True)
        old = b"campus-photo-anchors-sol-us-v1"
        current = b"campus-photo-anchors-sol-us-stream-v1"
        self.image.write_bytes(b" ".join(markers).replace(current, old))
        with self.assertRaisesRegex(ValueError, "Missing student capability"):
            release.verify_archive(self.archive, signed=False, sol=True)
        self.image.write_bytes(b" ".join((*markers, old)))
        with self.assertRaisesRegex(ValueError, "Forbidden student capability"):
            release.verify_archive(self.archive, signed=False, sol=True)
        self.image.write_bytes(b"\0".join((*markers, *release.STRIPPABLE_RPCS)))
        release.verify_archive(self.archive, signed=False, sol=True)
        self.image.write_bytes(b" ".join(markers).replace(b"student_campus_sol_pending",
                                                         b"student_campus_sol_pending_old"))
        with self.assertRaisesRegex(ValueError, "Unexpected student route inventory"):
            release.verify_archive(self.archive, signed=False, sol=True)
        self.image.write_bytes(b" ".join(markers))
        with patch.object(release, "verify_signature", return_value={}), self.assertRaisesRegex(ValueError, "HealthKit"):
            release.verify_archive(self.archive, signed=True, sol=True)
        for missing in markers:
            self.image.write_bytes(b" ".join(x for x in markers if x != missing))
            with self.assertRaisesRegex(ValueError, "Missing"):
                release.verify_archive(self.archive, signed=False, sol=True)
        for legacy in release.LEGACY_ROUTES + (b"campus_personality_anchors",):
            self.image.write_bytes(b"\0".join((*markers, legacy)))
            with self.assertRaisesRegex(ValueError, "Forbidden unscoped RPC"):
                release.verify_archive(self.archive, signed=False, sol=True)
        for forbidden in (b"privateSol.code", b"Paste your pairing code", b"Amazon Nova Pro", b"Amazon Bedrock",
                          b"campus-anchors-nova-us-v1", b"campus-nova-rehearsal-96-v1", b"answer_campus_anchor",
                          b"campus-personality-anchors-nova-us-v1", b"campus-photo-anchors-nova-us-v1",
                          b"us.api.openai.com", b"OPENAI_API_KEY", b"supabase_refresh_token.\0",
                          b"supabase_user_id.\0", b"supabase_onboarding_step.\0", b"set_grow_notification",
                          b"written-answers-v1", b"written.grow.allow.", *release.SOL_REMOVED_COPY, *release.FORBIDDEN):
            self.image.write_bytes(b" ".join((*markers, forbidden)))
            with self.assertRaisesRegex(ValueError, "Forbidden"):
                release.verify_archive(self.archive, signed=False, sol=True)

    def test_photo_review_permission_and_contract_match_the_timed_device_pass(self):
        for phrase in ("random order", "on your iPhone", "30 seconds", "label counts", "private US storage"):
            self.assertIn(phrase, release.ANCHOR_PHOTO_NOTICE)
        self.assertNotRegex(release.ANCHOR_PHOTO_NOTICE, r"\d+ (random )?photos")
        self.assertIn(b"campus-photo-anchors-nova-us-v1", release.ANCHOR_ROUTE)
        self.assertIn(b"campus-anchors-nova-us-v1", release.ANCHOR_ROUTE)
        self.assertIn(b"campus-profile-nova-us-v1", release.PROFILE_ROUTE)
        self.assertIn(b"campus-nova-rehearsal-96-v1", release.ANCHOR_ROUTE)
        self.assertIn(b"join_campus_rehearsal", release.ANCHOR_ROUTE)
        self.assertIn(b"campus-photo-anchors-us-v2", release.FORBIDDEN)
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
        info.update(NSPhotoLibraryUsageDescription=release.ANCHOR_PHOTO_NOTICE,
                    WrittenXNativeClientID="public-example", NSHealthShareUsageDescription="Workouts",
                    NSLocationWhenInUseUsageDescription="Choose a city",
                    CFBundleURLTypes=[dict(CFBundleURLSchemes=["com.written.datingapp.x"])])
        for key in ("WrittenXNativeClientID", "CFBundleURLTypes", "NSHealthShareUsageDescription",
                    "NSLocationWhenInUseUsageDescription"):
            path.write_bytes(plistlib.dumps({k: v for k,v in info.items() if k != key}))
            with self.assertRaisesRegex(ValueError, "Missing"):
                release.verify_archive(self.archive, signed=False, anchors=True)
        path.write_bytes(plistlib.dumps(info))
        release.verify_archive(self.archive, signed=False, anchors=True)
        with patch.object(release, "verify_signature", return_value={}), self.assertRaisesRegex(ValueError, "HealthKit"):
            release.verify_archive(self.archive, signed=True, anchors=True)
        with patch.object(release, "verify_signature", return_value={"com.apple.developer.healthkit": True}) as verify:
            release.verify_archive(self.archive, signed=True, anchors=True)
            self.assertEqual(verify.call_args_list, [call(self.app, release.BUNDLE),
                                                    call(self.extension, release.BUNDLE + ".NotificationService")])
        for removed in markers:
            self.image.write_bytes(b" ".join(x for x in markers if x != removed))
            with self.assertRaisesRegex(ValueError, "Missing"):
                release.verify_archive(self.archive, signed=False, anchors=True)
        for forbidden in release.PROFILE_ROUTE + release.FORBIDDEN + release.SOL_ROUTE + release.SOL_ONLY_RPCS + release.STRIPPABLE_RPCS:
            self.image.write_bytes(b" ".join((*markers, forbidden)))
            with self.assertRaisesRegex(ValueError, "Forbidden"):
                release.verify_archive(self.archive, signed=False, anchors=True)
        path.write_bytes(original)
        for forbidden in release.ANCHOR_ROUTE + release.SOL_ROUTE + release.SOL_ONLY_RPCS + release.STRIPPABLE_RPCS:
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
