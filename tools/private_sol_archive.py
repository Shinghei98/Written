"""Build and verify an isolated private interview. Never upload, invite or provision.

Run from the repository with python3 -IB tools/private_sol_archive.py. Snapshot
inputs include current tracked and untracked files, without staging anything.
Only allowlisted inputs are materialized in the private build. The digest of the
full source tree records which working copy was used without copying its secrets.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from student_archive import BUNDLE, TEAM, require, verify_signature  # noqa: E402

OUTPUT = ROOT / "out/private-sol-flight"
PROJECT = Path("Written.xcodeproj")
PBX = PROJECT / "project.pbxproj"
SCHEME = PROJECT / "xcshareddata/xcschemes/Written.xcscheme"
APP_ID = "6795311162"
FLAG = "WRITTEN_PRIVATE_SOL"
EXPORT = dict(method="app-store-connect", destination="upload", teamID=TEAM,
              signingStyle="automatic", manageAppVersionAndBuildNumber=False,
              testFlightInternalTestingOnly=True, uploadSymbols=True)
SOURCES = ("Written", str(PROJECT), "Written-Info.plist", "Written.entitlements",
           "NotificationService", "ShareToWritten", "WrittenUITests")
FILES = {
    PBX, SCHEME, Path("Written-Info.plist"), Path("Written.entitlements"),
    Path("Written/WrittenApp.swift"), Path("Written/Views/BrandFont.swift"),
    Path("Written/Services/PrivateSolDeck.swift"), Path("Written/Services/PrivateSolModel.swift"),
    Path("Written/Views/PrivateSolGrowView.swift"),
    Path("Written/Resources/Fonts/Quicksand-Regular.ttf"),
    Path("Written/Resources/Fonts/Quicksand-OFL.txt"), Path("Written/PrivacyInfo.xcprivacy"),
    Path("Written/Assets.xcassets/Contents.json"), Path("NotificationService/Info.plist"),
}
ASSETS = {"AccentColor.colorset/Contents.json", "AppIcon.appiconset/Contents.json",
          "AppIcon.appiconset/AppIcon.png", "WrittenSignature.imageset/Contents.json",
          "WrittenSignature.imageset/signature.png", "PlantSapling.imageset/Contents.json",
          "PlantSapling.imageset/plant-sapling.pdf"}
FILES.update(Path("Written/Assets.xcassets") / asset for asset in ASSETS)
EXTENSION = Path("NotificationService/NotificationService.swift")
BLOCKED = (b".supabase.co", b"sb_publishable_", b"sb_secret_", b"sk-proj-",
           b"BEGIN PRIVATE KEY", b"request_campus_", b"join_campus_rehearsal",
           b"request_personality_analysis", b"WRITTEN_LOCAL_GROW_SAMPLE",
           b"WRITTEN_CAMPUS_", b"Data 1/", b"StagingGrowRun", b"PushDelegate")
# Short string constants may be encoded inline in optimized arm64 executables.
MARKERS = (b"PrivateSolModel", b"PrivateSolDeck", b"PrivateSolGrowView",
           b"privateSol.preparing", b"privateSol.question", b"privateSol.complete")

# Keep the existing signed extension identity. A push delivered to an existing
# installation must never initiate the normal extension's network requests.
PASS_THROUGH = b"""import UserNotifications
final class NotificationService: UNNotificationServiceExtension {
    override func didReceive(_ request: UNNotificationRequest,
                            withContentHandler completion: @escaping (UNNotificationContent) -> Void) {
        completion(request.content)
    }
}
"""


def metadata(path):
    return plistlib.loads(path.read_bytes())


def project_versions():
    settings = (ROOT / PBX).read_text()
    def unique(name):
        values = set(re.findall(rf"\b{name} = ([^;]+);", settings))
        require(len(values) == 1, f"Review {name} across targets")
        return values.pop()
    require(unique("DEVELOPMENT_TEAM") == TEAM, "Unexpected signing team")
    return unique("MARKETING_VERSION"), int(unique("CURRENT_PROJECT_VERSION"))


def next_build(version, floor):
    """Local lower bound only. Apple's upload acknowledgement is authoritative."""
    locations = [Path.home() / "Library/Developer/Xcode/Archives", ROOT / "out", OUTPUT]
    for directory in locations:
        for info in directory.glob("*/*.xcarchive/Info.plist"):
            app = metadata(info).get("ApplicationProperties", {})
            if (app.get("CFBundleIdentifier") == BUNDLE and
                    app.get("CFBundleShortVersionString") == version and
                    str(app.get("CFBundleVersion")).isdigit()):
                floor = max(floor, int(app["CFBundleVersion"]))
    return floor + 1


def private_project(data):
    # The original project remains untouched. With synchronized Xcode groups,
    # the isolated source tree alone determines the source and resource phases.
    doc = plistlib.loads(subprocess.check_output(["plutil", "-convert", "xml1", "-o", "-", "-"], input=data))
    objects = doc["objects"]
    root = objects[doc["rootObject"]]
    targets = {objects[key]["name"]: objects[key] for key in root["targets"]}
    app = targets["Written"]
    app["dependencies"] = [key for key in app["dependencies"]
                           if objects[objects[key]["target"]]["name"] == "NotificationService"]
    require(len(app["dependencies"]) == 1, "Unexpected extension dependencies")
    root["packageReferences"] = []
    app["packageProductDependencies"] = []
    for obj in objects.values():
        if obj["isa"] == "PBXFrameworksBuildPhase":
            obj["files"] = []
        require(obj["isa"] != "PBXShellScriptBuildPhase", "Review shell scripts before packaging")
        settings = obj.get("buildSettings", {})
        settings.pop("WRITTEN_X_NATIVE_CLIENT_ID", None)
    # Remove now-unreferenced product/package nodes as well.
    for key, obj in list(objects.items()):
        if obj["isa"] in ("XCSwiftPackageProductDependency", "XCRemoteSwiftPackageReference") or "productRef" in obj:
            del objects[key]
    return plistlib.dumps(doc)


def transformed(path, data):
    if path == PBX:
        return private_project(data)
    if path == Path("Written-Info.plist"):
        info = plistlib.loads(data)
        require("INSendMessageIntent" in info["NSUserActivityTypes"], "Review notification entitlements")
        return plistlib.dumps({"NSUserActivityTypes": ["INSendMessageIntent"]})
    if path == Path("Written/WrittenApp.swift"):
        private, sep, _ = data.partition(b"\n#else\n")
        require(sep and b"#if WRITTEN_PRIVATE_SOL" in private and b"PrivateSolGrowView(" in private,
                "Missing standalone private root")
        return private + b"\n#endif\n"
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs():
    names = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others",
                                     "--exclude-standard", "--", *SOURCES], cwd=ROOT)
    hashes, files = {}, {}
    for name in sorted(set(filter(None, names.split(b"\0")))):
        path = Path(os.fsdecode(name))
        full = ROOT / path
        require(full.resolve() == full and ".." not in path.parts, "Unsafe source path")
        if not full.exists():  # Preserve working-tree deletions.
            continue
        require(full.is_file(), "Unexpected iOS input")
        data = full.read_bytes()
        hashes[str(path)] = digest(data)
        if path in FILES:
            files[path] = transformed(path, data)
    require(FILES.issubset(files), "Missing required build inputs")
    files[EXTENSION] = PASS_THROUGH
    for path, data in files.items():
        require(not any(token in data for token in BLOCKED), f"Unexpected private input in {path.name}")
    return digest(json.dumps(hashes, sort_keys=True).encode()), files


def snapshot(version, build):
    revision, files = inputs()
    OUTPUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=f"{build}-", dir=OUTPUT))
    for path, data in files.items():
        dest = folder / "source" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    record = dict(version=version, build=str(build), revision=revision,
                  files={str(p): digest(data) for p, data in files.items()})
    (folder / "snapshot.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    (folder / "Internal.plist").write_bytes(plistlib.dumps(EXPORT))
    print(f"Snapshot {folder}", flush=True)
    return folder


def verify_snapshot(folder):
    record = json.loads((folder / "snapshot.json").read_text())
    require(metadata(folder / "Internal.plist") == EXPORT, "Internal export settings changed")
    source = folder / "source"
    files = {}
    for item in source.rglob("*"):
        require(not item.is_symlink(), "Symlink in build")
        path = item.relative_to(source)
        if item.is_file() and not (path.parts[0] == PROJECT.name and
                                   ("xcuserdata" in path.parts or path.name == "contents.xcworkspacedata")):
            files[str(path)] = digest(item.read_bytes())
    require(set(map(Path, files)) == FILES | {EXTENSION} and files == record["files"], "Snapshot inputs changed")
    return record


def command(folder, build, *, simulator):
    dest = "generic/platform=iOS Simulator" if simulator else "generic/platform=iOS"
    args = ["xcodebuild", "-quiet", "-project", PROJECT.name, "-scheme", "Written",
            "-configuration", "Release", "-destination", dest,
            "-derivedDataPath", str(folder / "DerivedData"),
            "-disableAutomaticPackageResolution", "-skipPackageUpdates",
            f"CURRENT_PROJECT_VERSION={build}", f"SWIFT_ACTIVE_COMPILATION_CONDITIONS={FLAG}",
            "WRITTEN_REVIEWER_CODE=", "WRITTEN_REVIEWER_PHONE=", "WRITTEN_X_NATIVE_CLIENT_ID="]
    if simulator:
        return args + ["ARCHS=arm64", "build"]
    return args + ["-archivePath", str(folder / "Written.xcarchive"), "archive"]


def uuids(path):
    output = subprocess.check_output(["xcrun", "dwarfdump", "--uuid", str(path)], text=True)
    return set(re.findall(r"UUID: ([0-9A-Fa-f-]+)", output))


def verify_app(app, record, archive=None):
    require({p.name for p in (app / "PlugIns").glob("*.appex")} == {"NotificationService.appex"},
            "Unexpected app extensions")
    for target, suffix in ((app, ""), (app / "PlugIns/NotificationService.appex", ".NotificationService")):
        info = metadata(target / "Info.plist")
        require(info.get("CFBundleIdentifier") == BUNDLE + suffix and
                str(info.get("CFBundleVersion")) == record["build"] and
                info.get("CFBundleShortVersionString") == record["version"], "Unexpected build identity")
        require(not any(info.get(k) for k in ("WrittenReviewerPhone", "WrittenReviewerCode",
                    "WrittenXNativeClientID", "FacebookAppID")), "Unexpected client configuration")
        image = target / info["CFBundleExecutable"]
        data = image.read_bytes()
        require(not any(marker in data for marker in BLOCKED), "Disallowed capability in executable")
        if target == app:
            require(all(marker in data for marker in MARKERS), "Missing private interview UI")
        else:
            require(b"image_url" not in data and b"URLSession" not in data, "Unsafe push extension")
        if archive:
            entitlements = verify_signature(target, BUNDLE + suffix)
            if target == app:
                require(entitlements.get("com.apple.developer.healthkit"), "Missing signed HealthKit entitlement")
            ids = uuids(image)
            require(ids and ids == uuids(archive / "dSYMs" / (target.name + ".dSYM")), "Wrong dSYM")
    shared = {"Info.plist", "embedded.mobileprovision", "_CodeSignature/CodeResources"}
    allowed = shared | {"Written", "PkgInfo", "PrivacyInfo.xcprivacy", "Assets.car",
                        "Quicksand-Regular.ttf", "Quicksand-OFL.txt",
                        "AppIcon60x60@2x.png", "AppIcon76x76@2x~ipad.png"}
    allowed.update("PlugIns/NotificationService.appex/" + name for name in shared | {"NotificationService"})
    for item in app.rglob("*"):
        require(not item.is_symlink() and (item.is_dir() or str(item.relative_to(app)) in allowed),
                "Unexpected private resource")


def accepted(archive, build):
    for item in metadata(archive / "Info.plist").get("Distributions", []):
        if (item.get("teamID") == TEAM and item.get("adamId") == APP_ID and
                item.get("destination") == "upload" and item.get("uploadedBuildNumber") == build and
                all(item.get(k, {}).get("state") == "success" and not item[k].get("errors")
                    for k in ("preparationEvent", "uploadEvent"))):
            return True
    return False


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--snapshot-only", action="store_true")
    mode.add_argument("--simulator", action="store_true", help="Release simulator build only")
    mode.add_argument("--archive", action="store_true", help="Signed local archive only")
    mode.add_argument("--verify", type=Path, help="Verify an existing private archive folder")
    mode.add_argument("--status", type=Path, help="Also verify Apple's upload acknowledgement")
    parser.add_argument("--build", type=int, help="Explicit higher build number, e.g. after a server collision")
    args = parser.parse_args()
    folder = args.verify or args.status
    if not folder:
        version, floor = project_versions()
        minimum = next_build(version, floor)
        build = minimum if args.build is None else args.build
        require(build >= minimum, "Build number already in use locally")
        print(f"Written {version} ({build}) Release {FLAG}. Locally inferred next build.", flush=True)
        if not (args.archive or args.snapshot_only or args.simulator):
            return
        folder = snapshot(version, build)
        verify_snapshot(folder)
        if args.snapshot_only:
            return
        with (folder / "build.log").open("xb") as log:
            result = subprocess.run(command(folder, build, simulator=args.simulator), cwd=folder / "source",
                                    stdout=log, stderr=subprocess.STDOUT)
        require(result.returncode == 0, f"Build failed. Inspect {folder / 'build.log'}")
    record = verify_snapshot(folder)
    if args.simulator:
        app = folder / "DerivedData/Build/Products/Release-iphonesimulator/Written.app"
        verify_app(app, record)
        print(f"Verified simulator app {app}")
        return
    archive = folder / "Written.xcarchive"
    verify_app(archive / "Products/Applications/Written.app", record, archive)
    print(f"Verified signed private archive {record['version']} ({record['build']}), internal-only export options.")
    if args.status:
        require(accepted(archive, record["build"]), "No matching upload acknowledgement from Apple")
        print(f"Apple acknowledged upload. Processing and tester access require separate checks at "
              f"https://appstoreconnect.apple.com/apps/{APP_ID}/testflight/ios")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
