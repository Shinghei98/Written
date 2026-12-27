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
VERSION = "92"  # 90 was uploaded internally. 91 is reserved for internal verification.
FLAGS = "WRITTEN_CAMPUS_PROFILE WRITTEN_CAMPUS_STUDENT"
PHOTO_NOTICE = ("Written uses the photos you select for your private profile. Only the still images you choose "
                "in Written are saved as smaller copies, with dates and available place names, in private US storage.")
REQUIRED = (
    b"request_campus_profile", b"campus_profile_status", b"revoke_campus_profile",
    b"campus-profile-us-v1", b"set_grow_notification", b"Campus imports are available by invitation.",
    b"com.instagram.sharedSticker.backgroundImage", b"campus.continuePersonality",
)
FORBIDDEN = (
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


def build_command(archive, *, signed):
    command = [
        "xcodebuild", "-quiet", "-project", PROJECT.name, "-scheme", "Written",
        "-configuration", "Release", "-destination", "generic/platform=iOS",
        "-onlyUsePackageVersionsFromResolvedFile", "-archivePath", str(archive),
        f"CURRENT_PROJECT_VERSION={VERSION}", f"SWIFT_ACTIVE_COMPILATION_CONDITIONS={FLAGS}",
        f"INFOPLIST_KEY_NSPhotoLibraryUsageDescription={PHOTO_NOTICE}",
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


def verify_archive(archive, *, signed):
    app = archive / "Products/Applications/Written.app"
    require({x.name for x in (app / "PlugIns").glob("*.appex")} == {"NotificationService.appex"},
            "Expected only the notification extension")
    for path, bundle in [(app, BUNDLE), (app / "PlugIns/NotificationService.appex", BUNDLE + ".NotificationService")]:
        info = plistlib.loads((path / "Info.plist").read_bytes())
        require(info.get("CFBundleIdentifier") == bundle and str(info.get("CFBundleVersion")) == VERSION,
                f"Unexpected bundle or version in {path.name}")
        if bundle == BUNDLE:
            require(info.get("NSPhotoLibraryUsageDescription") == PHOTO_NOTICE,
                    "Unexpected student photo permission notice")
        require(not any(info.get(k) for k in ("WrittenReviewerPhone", "WrittenReviewerCode", "WrittenXNativeClientID")),
                f"Reviewer or replay configuration in {path.name}")
        if signed:
            verify_signature(path, bundle)
    image = (app / "Written").read_bytes()
    for marker in REQUIRED:
        require(marker in image, f"Missing student capability: {marker.decode()}")
    for marker in FORBIDDEN:
        require(marker not in image, f"Forbidden student capability: {marker.decode()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Check version and team pins only (default)")
    modes.add_argument("--unsigned", action="store_true", help="CI archive and inspection without signing")
    modes.add_argument("--archive", action="store_true", help="Archive locally with existing signing assets")
    args = parser.parse_args()
    project_check()
    print(f"Student campus {VERSION}, Release, {FLAGS}. No distribution.", flush=True)
    if not (args.archive or args.unsigned):
        return
    if args.archive:
        changes = subprocess.check_output(["git", "status", "--porcelain", "--", "Written", PROJECT.name,
                                           "Written-Info.plist", "Written.entitlements", "NotificationService",
                                           "tools/student_archive.py"], cwd=ROOT)
        require(not changes.strip(), "Resolve pending iOS changes before signing.")
    archive = Path(tempfile.mkdtemp(prefix="written-student-")) / "Written.xcarchive"
    print(f"Archive {archive}", flush=True)
    subprocess.run(build_command(archive, signed=args.archive), cwd=ROOT, check=True)
    verify_archive(archive, signed=args.archive)
    print("Verified student app, notification extension, campus routing and digital notebook.")


if __name__ == "__main__":
    main()
