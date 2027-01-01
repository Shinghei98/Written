"""Build or inspect an opt-in campus archive. Never upload or provision."""
import argparse
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "Written.xcodeproj"
TEAM = "947DHTL37S"
BUNDLE = "com.written.datingapp"
VERSION = "96"  # Dedicated student build number. Leave the public target unchanged.
SOL_VERSION = "99"
FLAGS = "WRITTEN_CAMPUS_PROFILE WRITTEN_CAMPUS_STUDENT"
PHOTO_NOTICE = ("Written uses the photos you select for your private profile. Only the still images you choose "
                "in Written are saved as smaller copies, with dates and available place names, in private US storage.")
ANCHOR_PHOTO_NOTICE = ("Written can check photos you allow in random order on your iPhone for up to 30 seconds. "
                       "You can share label counts for questions or save smaller copies with dates and places "
                       "in private US storage.")
SOL_PHOTO_NOTICE = "Written uses photos you allow to suggest questions and build your profile."
PROFILE_ROUTE = (b"request_campus_profile", b"campus-profile-nova-us-v1")
SHARED_ANCHOR = (
    b"join_campus_rehearsal", b"campus_rehearsal_status",
    b"Set your location", b"Uses HealthKit to read your workouts and activity", b"ingest_x_replay_entry",
    b"request_campus_anchor_profile", b"request_campus_anchors", b"campus_anchors_status",
    b"revoke_campus_anchors", b"request_campus_photo_anchors",
    b"campus.photos.random", b"campus.photos.uploadForProfile", b"campus.photos.confirmShuffle",
    b"campus.anchors.open", b"campus.questions.skip", b"campus.corrections",
    b"campus_corrections", b"retract_campus_correction",
)
ANCHOR_ROUTE = SHARED_ANCHOR + (
    b"campus.joinRehearsal",
    b"campus-nova-rehearsal-96-v1", b"campus-anchors-nova-us-v1",
    b"campus-photo-anchors-nova-us-v1", b"answer_campus_anchor",
)
# Student Sol shares Written's auth project. Each student-only operation must
# have its own RPC, including enrollment, review and correction writes.
CAMPUS_RPCS = (
    b"join_campus_rehearsal", b"campus_rehearsal_status",
    b"request_campus_anchor_profile", b"campus_profile_status", b"revoke_campus_profile",
    b"request_campus_anchors", b"campus_anchors_status", b"revoke_campus_anchors",
    b"request_campus_photo_anchors", b"campus_corrections", b"retract_campus_correction",
)
SOL_ONLY_RPCS = (b"campus_sol_joint", b"commit_campus_sol_deck", b"campus_sol_pending", b"prewarm_profile")
PERSONALITY_ROUTES = (
    b"personality_claim_review", b"personality_claim_evidence", b"edit_personality_claim",
    b"summary_distilled_records", b"disconnect_all",
    b"stage_personality_photo_page", b"personality_story_status", b"personality_questions",
    b"favourite_personality_question", b"answer_personality_question", b"neutral_personality_question",
    b"personality_origin_art", b"memory_hometown", b"save_memory_hometown",
)
# The app currently has no live callers of SyncService.deleteSource.
# Swift can strip that method. Check its source binding below regardless.
STRIPPABLE_ROUTES = (b"forget_source",)
LIVE_ROUTES = CAMPUS_RPCS + SOL_ONLY_RPCS + PERSONALITY_ROUTES
LEGACY_ROUTES = LIVE_ROUTES + STRIPPABLE_ROUTES
STUDENT_RPCS = tuple(b"student_" + name for name in LIVE_ROUTES)
STRIPPABLE_RPCS = tuple(b"student_" + name for name in STRIPPABLE_ROUTES)
SOL_ROUTE = (
    b"campus-anchors-sol-us-v1", b"campus-anchors-sol-us-music-v1", b"campus-photo-anchors-sol-us-stream-v1",
    b"campus-sol-breadth-us-v1",
    b"WrittenStudentProject", b"WrittenStudentPublishableKey",
    b"written-student-sol-answers-v1", b"written.student.sol.grow.",
) + STUDENT_RPCS
SHARED = (
    b"campus_profile_status", b"revoke_campus_profile",
    b"set_grow_notification",
    b"com.instagram.sharedSticker.backgroundImage",
)
COMMON = SHARED + (b"Amazon Nova Pro on Amazon Bedrock", b"Campus access is unavailable right now.")
REQUIRED = COMMON + PROFILE_ROUTE
SOL_REQUIRED = tuple(m for m in SHARED + SHARED_ANCHOR if m not in CAMPUS_RPCS + (b"set_grow_notification",)) + SOL_ROUTE + (
    b"personality.back", b"Paste & analyze", b"campus.saved.review",
    b"campus.inference", b"Growing your profile",
    b"NotificationPermissionRequest",
)
FORBIDDEN = (
    # Old installed clients retain their absolute photo timeout. A fresh
    # student archive must opt into the queue-aware grant exclusively.
    b"campus-photo-anchors-sol-us-v1",
    b"campus-profile-us-v1", b"campus-anchors-us-v1", b"campus-photo-anchors-us-v2",
    b"Luna collects details", b"Sol uses them",
    b"campus-photo-anchors-us-v1", b"StagingGrowRun", b"StagingPhotoAnchors", b"WRITTEN_LOCAL_GROW_SAMPLE",
    b"request_personality_analysis", b"written-toon-", b"written-photo-timing.csv", b"written-phone-timing.jsonl",
    b"stickers.purchase", b"stickers.notebookOffer", b"sticker_share_checkout",
    b"functions/v1/sticker-checkout", b"Share on Instagram for free stickers!", b"Get sticker pack",
    b"privateSol.code", b"Paste your pairing code", b"PrivateSolModel", b"PrivateSolGrowView",
    b"privateSol.question", b"privateSol.preparing", b"privateSol.complete",
    b"api.openai.com", b"OPENAI_API_KEY", b"OPENAI_ADMIN_KEY", b"sk-proj-", b"sk-admin-",
)
SOL_REMOVED_COPY = (
    b"Know when someone answers", b"Written can also tell you when a Grow step finishes.",
    b"Someone you invited says yes", b"Stay in the loop",
    b"Want to know when it", b"You can change notifications in iPhone Settings.",
    b"When a Grow step finishes while you",
    b"campus.continuePersonality", b"Continue with text only", b"Continue to Personality",
    # Short labels may be inlined. The screen and gauge type names also
    # distinguish the old student archive with both communication controls.
    b"CommunicationStyleView", b"FlirtGauge",
    b"What's your communication style?", b"Flirt level", b"Response time",
    b"FLIRT LEVEL", b"RESPONSE TIME",
    b"campus.joinRehearsal", b"Join the campus rehearsal", b"Join rehearsal", b"Joining rehearsal",
    b"Checking campus access", b"Campus access is unavailable right now.", b"The rehearsal isn",
    b"check campus access", b"confirm campus access", b"Join the rehearsal in Grow first.",
    b"test session", b"testing session",
    b"Written uses OpenAI in the US", b"connect and analyze with OpenAI",
    b"Stickers are digital only during", b"shares label counts with OpenAI",
    b"Written uploads smaller JPEGs", b"Large uploads can use a lot of data",
    b"You can get questions without uploading any photos.",
    b"This removes your answers from this round.", b"Only you can see what you marked False.",
    b"Written can consider this statement again in future profiles.",
    b"Written is still checking your sources.", b"Loading your Memories",
    b"Ranked by confidence. Open a term", b"Open a claim to see its evidence or edit it.",
    b"Hidden claims stay out of learning", b"Personality reply from ", b"Connected apps",
    b"No claims yet. Add something Written missed.", b"Your wording will replace your answer",
    b"You can switch apps and come back later.", b"Written checks your connected Chewy",
)
SOL_FORBIDDEN = FORBIDDEN + PROFILE_ROUTE + SOL_REMOVED_COPY + (
    b"campus-nova-", b"campus-anchors-nova-", b"campus-photo-anchors-nova-",
    b"campus-personality-anchors-nova-", b"Nova Pro", b"Amazon Bedrock", b"answer_campus_anchor",
    b"supabase_refresh_token.\0", b"supabase_onboarding_step.\0", b"supabase_user_id.\0",
    b"written-answers-v1", b"set_grow_notification", b"written.grow.allow.", b"written.grow.pending.",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def written_bindings():
    """Require one canonical Written pair and an independently identified replay project."""
    app = (ROOT / "Written/AppConfig.swift").read_text()
    replay = (ROOT / "aws/campus/profile/profile_replay.py").read_text()
    projects = re.findall(r'^\s*static let supabaseURL = URL\(string: "https://([a-z0-9]{20})\.supabase\.co"\)!$', app, re.M)
    keys = re.findall(r'^\s*static let supabaseAnonKey = "(sb_publishable_[A-Za-z0-9_-]{20,128})"$', app, re.M)
    written = re.findall(r'^PILOT = "([a-z0-9]{20})"$', replay, re.M)
    fixtures = re.findall(r'^PROJECT = "([a-z0-9]{20})"$', replay, re.M)
    require(len(projects) == len(keys) == len(fixtures) == 1 and projects == written
            and fixtures != projects, "Cannot identify the Written and replay bindings")
    return projects[0], keys[0], fixtures[0]


def student_binding():
    project = os.environ.get("WRITTEN_STUDENT_PROJECT", "")
    public_key = os.environ.get("WRITTEN_STUDENT_PUBLISHABLE_KEY", "")
    require(re.fullmatch(r"[a-z0-9]{20}", project)
            and re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]{20,128}", public_key),
            "Supply the existing Written project and its publishable key")
    require((project, public_key) == written_bindings()[:2],
            "Student Sol requires the exact Written project and public key pair")
    return project, public_key


def write_student_config(archive):
    """Keep public configuration out of command lines and out of the source tree."""
    project, public_key = student_binding()
    with (archive.parent / "Student.xcconfig").open("x") as stream:
        stream.write(f"WRITTEN_STUDENT_PROJECT = {project}\n")
        stream.write(f"WRITTEN_STUDENT_PUBLISHABLE_KEY = {public_key}\n")


def verify_student_binding(app, info):
    project, public_key = student_binding()
    require(info.get("WrittenStudentProject") == project
            and info.get("WrittenStudentPublishableKey") == public_key,
            "Student project binding mismatch")
    replay = written_bindings()[2].encode()
    for item in app.rglob("*"):
        require(not item.is_symlink(), "Unexpected student resource symlink")
        if item.is_file():
            content = item.read_bytes()
            require(replay not in content, "Replay identity embedded in the student app")
            if "PlugIns" in item.relative_to(app).parts:
                require(not any(marker in content for marker in (
                    b"supabase_refresh_token", b"supabase_onboarding_step", b"supabase_user_id",
                    project.encode(), public_key.encode())), "Student account binding in an extension")
            # A binary plist can concatenate adjacent strings without a delimiter.
            # Remove the verified public value before scanning for other keys.
            if item == app / "Info.plist":
                content = content.replace(public_key.encode(), b"", 1)
                content = content.replace(project.encode(), b"", 1)
            require(project.encode() not in content, "Unexpected literal project in a student resource")
            require(not any(marker in content for marker in (
                b"sb_secret_", b"sk-proj-", b"sk-admin-", b"BEGIN PRIVATE KEY",
                b"BEGIN EC PRIVATE KEY", b"BEGIN RSA PRIVATE KEY")),
                "Forbidden private credential in a student resource")
            require(not re.search(rb"sb_publishable_[A-Za-z0-9_-]{20,}|[a-z0-9]{20}\.supabase\.co\b", content),
                    "Unexpected server binding in a student resource")


def project_check():
    settings = (PROJECT / "project.pbxproj").read_text()
    for name, value in (("CURRENT_PROJECT_VERSION", "89"), ("DEVELOPMENT_TEAM", TEAM)):
        require(set(re.findall(rf"\b{name} = ([^;]+);", settings)) == {value}, f"Review {name} across targets")


def check_student_routes():
    sync = (ROOT / "Written/Services/SyncService.swift").read_text()
    require(re.search(r'#if WRITTEN_STUDENT_SOL\s+static let forgetSource = "student_forget_source"\s+'
                      r'#else\s+static let forgetSource = "forget_source"\s+#endif', sync)
            and re.search(r'PostgREST\.callFunction\(\s*SyncServiceRoute\.forgetSource,', sync),
            "Review the isolated source removal route")


def build_flags(*, anchors=False, sol=False):
    flags = FLAGS + (" WRITTEN_CAMPUS_ANCHORS" if anchors or sol else "")
    return flags + (" WRITTEN_STUDENT_SOL" if sol else "")


def photo_notice(*, anchors, sol):
    if sol:
        return SOL_PHOTO_NOTICE
    return ANCHOR_PHOTO_NOTICE if anchors else PHOTO_NOTICE


def build_command(archive, *, signed, anchors=False, sol=False):
    anchors = anchors or sol
    flags = build_flags(anchors=anchors, sol=sol)
    command = [
        "xcodebuild", "-quiet", "-project", PROJECT.name, "-scheme", "Written",
        "-configuration", "Release", "-destination", "generic/platform=iOS",
        "-onlyUsePackageVersionsFromResolvedFile", "-archivePath", str(archive),
        f"CURRENT_PROJECT_VERSION={SOL_VERSION if sol else VERSION}", f"SWIFT_ACTIVE_COMPILATION_CONDITIONS={flags}",
        f"INFOPLIST_KEY_NSPhotoLibraryUsageDescription={photo_notice(anchors=anchors, sol=sol)}",
        "WRITTEN_REVIEWER_PHONE=", "WRITTEN_REVIEWER_CODE=",
        *([] if anchors else ["WRITTEN_X_NATIVE_CLIENT_ID="]),
    ]
    if sol:
        command.extend(["-xcconfig", str(archive.parent / "Student.xcconfig")])
    if not signed:
        command.append("CODE_SIGNING_ALLOWED=NO")
    return [*command, "archive"]


def verify_signature(target, bundle):
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(target)], check=True)
    raw = subprocess.check_output(["codesign", "-d", "--entitlements", ":-", str(target)],
                                  stderr=subprocess.DEVNULL)
    entitlements = plistlib.loads(raw)
    require(entitlements.get("application-identifier") == f"{TEAM}.{bundle}" and
            entitlements.get("com.apple.developer.team-identifier") == TEAM, "Unexpected signing identity")
    if bundle == BUNDLE:
        require(entitlements.get("aps-environment") in ("development", "production"), "Missing APNs entitlement")
    return entitlements


def verify_archive(archive, *, signed, anchors=False, sol=False):
    anchors = anchors or sol
    version = SOL_VERSION if sol else VERSION
    app = archive / "Products/Applications/Written.app"
    require({x.name for x in (app / "PlugIns").glob("*.appex")} == {"NotificationService.appex"},
            "Expected only the notification extension")
    for path, bundle in [(app, BUNDLE), (app / "PlugIns/NotificationService.appex", BUNDLE + ".NotificationService")]:
        info = plistlib.loads((path / "Info.plist").read_bytes())
        require(info.get("CFBundleIdentifier") == bundle and str(info.get("CFBundleVersion")) == version,
                f"Unexpected bundle or version in {path.name}")
        if bundle == BUNDLE:
            if sol:
                verify_student_binding(app, info)
            require(info.get("NSPhotoLibraryUsageDescription") == photo_notice(anchors=anchors, sol=sol),
                    "Unexpected student photo permission notice")
        require(not any(info.get(k) for k in ("WrittenReviewerPhone", "WrittenReviewerCode")),
                f"Reviewer configuration in {path.name}")
        if anchors and bundle == BUNDLE:
            client = info.get("WrittenXNativeClientID", "")
            require(isinstance(client, str) and client.strip() and "$(" not in client, "Missing X OAuth client")
            require(any("com.written.datingapp.x" in row.get("CFBundleURLSchemes", [])
                        for row in info.get("CFBundleURLTypes", [])), "Missing X callback")
            require(info.get("NSHealthShareUsageDescription") and info.get("NSLocationWhenInUseUsageDescription"),
                    "Missing Health or Location permission description")
        else:
            require(not info.get("WrittenXNativeClientID"), f"Reviewer or replay configuration in {path.name}")
        if signed:
            entitlements = verify_signature(path, bundle)
            if anchors and bundle == BUNDLE:
                require(entitlements.get("com.apple.developer.healthkit") is True, "Missing HealthKit entitlement")
    require(not any((app / name).exists() for name in ("GrowSamples.json", "local-grow-v1.json")),
            "Unexpected staging replay in student archive")
    image = (app / "Written").read_bytes()
    if sol:
        check_student_routes()
        required, forbidden = SOL_REQUIRED, SOL_FORBIDDEN
    else:
        required = COMMON + ANCHOR_ROUTE if anchors else REQUIRED
        forbidden = FORBIDDEN + SOL_ROUTE + STRIPPABLE_RPCS + SOL_ONLY_RPCS + (PROFILE_ROUTE if anchors else ANCHOR_ROUTE)
    for marker in required:
        require(marker in image, f"Missing student capability: {marker.decode()}")
    for marker in forbidden:
        require(marker not in image, f"Forbidden student capability: {marker.decode()}")
    if sol:
        compiled = set(re.findall(rb"(?<![A-Za-z0-9_])student_[A-Za-z0-9_]+", image))
        require(set(STUDENT_RPCS) <= compiled <= set(STUDENT_RPCS + STRIPPABLE_RPCS),
                "Unexpected student route inventory")
        # Every valid alias contains its old RPC as a suffix. Remove only
        # complete student names, then reject any remaining legacy route.
        for marker in STUDENT_RPCS + STRIPPABLE_RPCS:
            image = image.replace(marker, b"")
        for name in LEGACY_ROUTES + (b"campus_personality_anchors",):
            require(name not in image, f"Forbidden unscoped RPC: {name.decode()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Check version and team pins only (default)")
    modes.add_argument("--unsigned", action="store_true", help="CI archive and inspection without signing")
    modes.add_argument("--archive", action="store_true", help="Archive locally with existing signing assets")
    parser.add_argument("--anchors", action="store_true", help="Include the opt-in question route in a student archive")
    parser.add_argument("--sol", action="store_true", help="Build the student Sol route with anchors enabled")
    args = parser.parse_args()
    if (args.anchors or args.sol) and not (args.unsigned or args.archive):
        parser.error("--anchors and --sol require --unsigned or --archive")
    project_check()
    flags = build_flags(anchors=args.anchors, sol=args.sol)
    print(f"Student campus {SOL_VERSION if args.sol else VERSION}, Release, {flags}. No distribution.", flush=True)
    if not (args.archive or args.unsigned):
        return
    if args.archive:
        changes = subprocess.check_output(["git", "status", "--porcelain", "--", "Written", PROJECT.name,
                                           "Written-Info.plist", "Written.entitlements", "NotificationService",
                                           "tools/student_archive.py"], cwd=ROOT)
        require(not changes.strip(), "Resolve pending iOS changes before signing.")
    archive = Path(tempfile.mkdtemp(prefix="written-student-")) / "Written.xcarchive"
    print(f"Archive {archive}", flush=True)
    settings = dict(signed=args.archive, anchors=args.anchors or args.sol, sol=args.sol)
    if args.sol:
        write_student_config(archive)
    subprocess.run(build_command(archive, **settings), cwd=ROOT, check=True)
    verify_archive(archive, **settings)
    print("Verified student app, notification extension, campus routing and digital notebook.")


if __name__ == "__main__":
    main()
