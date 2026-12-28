"""Build or inspect an invitation-only campus archive. Never upload or provision."""
import argparse
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "Written.xcodeproj"
TEAM = "947DHTL37S"
BUNDLE = "com.written.datingapp"
VERSION = "93"  # Dedicated student build number. Leave the public target unchanged.
FLAGS = "WRITTEN_CAMPUS_PROFILE WRITTEN_CAMPUS_STUDENT"
PHOTO_NOTICE = ("Written uses the photos you select for your private profile. Only the still images you choose "
                "in Written are saved as smaller copies, with dates and available place names, in private US storage.")
ANCHOR_PHOTO_NOTICE = ("Written can check photos you allow in random order on your iPhone for up to 30 seconds. "
                       "You can share label counts for questions or save smaller copies with dates and places "
                       "in private US storage.")
PROFILE_ROUTE = (b"request_campus_profile", b"campus-profile-us-v1")
ANCHOR_ROUTE = (
    b"request_campus_anchor_profile", b"campus-anchors-us-v1",
    b"request_campus_anchors", b"campus_anchors_status", b"answer_campus_anchor", b"revoke_campus_anchors",
    b"request_campus_photo_anchors", b"campus-photo-anchors-us-v2",
    b"campus.photos.random", b"campus.photos.uploadForProfile", b"campus.photos.confirmShuffle",
    b"campus.anchors.allow", b"campus.questions.skip", b"campus.corrections",
    b"campus_corrections", b"retract_campus_correction",
)
COMMON = (
    b"campus_profile_status", b"revoke_campus_profile",
    b"set_grow_notification", b"Campus imports are available by invitation.",
    b"com.instagram.sharedSticker.backgroundImage", b"campus.continuePersonality",
)
REQUIRED = COMMON + PROFILE_ROUTE
FORBIDDEN = (
    b"campus-photo-anchors-us-v1", b"StagingGrowRun", b"StagingPhotoAnchors", b"WRITTEN_LOCAL_GROW_SAMPLE",
    b"Set your location", b"request_personality_analysis", b"written-toon-", b"written-photo-timing.csv", b"written-phone-timing.jsonl",
    b"stickers.purchase", b"stickers.notebookOffer", b"sticker_share_checkout",
    b"functions/v1/sticker-checkout", b"Share on Instagram for free stickers!", b"Get sticker pack",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def project_check():
    settings = (PROJECT / "project.pbxproj").read_text()
    for name, value in (("CURRENT_PROJECT_VERSION", "89"), ("DEVELOPMENT_TEAM", TEAM)):
        require(set(re.findall(rf"\b{name} = ([^;]+);", settings)) == {value}, f"Review {name} across targets")


def build_flags(*, anchors):
    return FLAGS + (" WRITTEN_CAMPUS_ANCHORS" if anchors else "")


def build_command(archive, *, signed, anchors=False):
    flags = build_flags(anchors=anchors)
    command = [
        "xcodebuild", "-quiet", "-project", PROJECT.name, "-scheme", "Written",
        "-configuration", "Release", "-destination", "generic/platform=iOS",
        "-onlyUsePackageVersionsFromResolvedFile", "-archivePath", str(archive),
        f"CURRENT_PROJECT_VERSION={VERSION}", f"SWIFT_ACTIVE_COMPILATION_CONDITIONS={flags}",
        f"INFOPLIST_KEY_NSPhotoLibraryUsageDescription={ANCHOR_PHOTO_NOTICE if anchors else PHOTO_NOTICE}",
        "WRITTEN_REVIEWER_PHONE=", "WRITTEN_REVIEWER_CODE=", "WRITTEN_X_NATIVE_CLIENT_ID=",
    ]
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


def verify_archive(archive, *, signed, anchors=False):
    app = archive / "Products/Applications/Written.app"
    require({x.name for x in (app / "PlugIns").glob("*.appex")} == {"NotificationService.appex"},
            "Expected only the notification extension")
    for path, bundle in [(app, BUNDLE), (app / "PlugIns/NotificationService.appex", BUNDLE + ".NotificationService")]:
        info = plistlib.loads((path / "Info.plist").read_bytes())
        require(info.get("CFBundleIdentifier") == bundle and str(info.get("CFBundleVersion")) == VERSION,
                f"Unexpected bundle or version in {path.name}")
        if bundle == BUNDLE:
            require(info.get("NSPhotoLibraryUsageDescription") == (ANCHOR_PHOTO_NOTICE if anchors else PHOTO_NOTICE),
                    "Unexpected student photo permission notice")
        require(not any(info.get(k) for k in ("WrittenReviewerPhone", "WrittenReviewerCode", "WrittenXNativeClientID")),
                f"Reviewer or replay configuration in {path.name}")
        if signed:
            verify_signature(path, bundle)
    require(not any((app / name).exists() for name in ("GrowSamples.json", "local-grow-v1.json")),
            "Unexpected staging replay in student archive")
    image = (app / "Written").read_bytes()
    for marker in (COMMON + ANCHOR_ROUTE if anchors else REQUIRED):
        require(marker in image, f"Missing student capability: {marker.decode()}")
    for marker in FORBIDDEN + (PROFILE_ROUTE if anchors else ANCHOR_ROUTE):
        require(marker not in image, f"Forbidden student capability: {marker.decode()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Check version and team pins only (default)")
    modes.add_argument("--unsigned", action="store_true", help="CI archive and inspection without signing")
    modes.add_argument("--archive", action="store_true", help="Archive locally with existing signing assets")
    parser.add_argument("--anchors", action="store_true", help="Include the opt-in question route in a student archive")
    args = parser.parse_args()
    if args.anchors and not (args.unsigned or args.archive):
        parser.error("--anchors requires --unsigned or --archive")
    project_check()
    flags = build_flags(anchors=args.anchors)
    print(f"Student campus {VERSION}, Release, {flags}. No distribution.", flush=True)
    if not (args.archive or args.unsigned):
        return
    if args.archive:
        changes = subprocess.check_output(["git", "status", "--porcelain", "--", "Written", PROJECT.name,
                                           "Written-Info.plist", "Written.entitlements", "NotificationService",
                                           "tools/student_archive.py"], cwd=ROOT)
        require(not changes.strip(), "Resolve pending iOS changes before signing.")
    archive = Path(tempfile.mkdtemp(prefix="written-student-")) / "Written.xcarchive"
    print(f"Archive {archive}", flush=True)
    subprocess.run(build_command(archive, signed=args.archive, anchors=args.anchors), cwd=ROOT, check=True)
    verify_archive(archive, signed=args.archive, anchors=args.anchors)
    print("Verified student app, notification extension, campus routing and digital notebook.")


if __name__ == "__main__":
    main()
