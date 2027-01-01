"""Build a signed student Sol xcarchive without Xcode's final directory move.

python3.12 -IB tools/student_install_archive.py --packages /path/to/SourcePackages
python3.12 -IB tools/student_install_archive.py --verify /path/to/isolated-build

Release inputs are copied from the current working tree and sealed by digest.
No staging, provisioning, export, or upload occurs. Do not distribute a build
until the app's backend binding has been checked against the intended target.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import student_archive as student
from private_sol_archive import EXPORT, SOURCES, metadata, uuids
from student_archive import require


def inputs():
    """Include uncommitted app changes, excluding ignored and developer-specific files."""
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others",
                                     "--exclude-standard", "-z", "--", *SOURCES], cwd=ROOT)
    files = {}
    for name in sorted(set(filter(None, names.split(b"\0")))):
        path = Path(os.fsdecode(name))
        full = ROOT / path
        require(full.resolve() == full and ".." not in path.parts, "Unexpected indirect input")
        if not full.exists():
            continue
        require(full.is_file() and "xcuserdata" not in path.parts and
                path.suffix.lower() not in {".p8", ".p12", ".pem", ".mobileprovision", ".key"},
                "Unexpected release input")
        files[path.as_posix()] = full.read_bytes()
    require({"Written.xcodeproj/project.pbxproj", "Written/Services/CampusAnchors.swift",
             "Written/Services/PrivateSolDeck.swift", "Written/AppConfig.swift"} <= files.keys(),
            "Missing student source files")
    return files


def manifest(files):
    return {name: sha256(data).hexdigest() for name, data in files.items()}


def snapshot():
    student.project_check()
    files = inputs()
    base = ROOT / "out/student-sol-archives"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=student.SOL_VERSION + "-", dir=base))
    for name, data in files.items():
        target = folder / "source" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (folder / "inputs.json").write_text(json.dumps(manifest(files), sort_keys=True, indent=2) + "\n")
    (folder / "Internal.plist").write_bytes(plistlib.dumps(EXPORT))
    student.write_student_config(folder / "Written.xcarchive")
    return folder


def verify_inputs(folder):
    source = folder / "source"
    project, public_key = student.student_binding()
    require((folder / "Student.xcconfig").read_text() ==
            f"WRITTEN_STUDENT_PROJECT = {project}\nWRITTEN_STUDENT_PUBLISHABLE_KEY = {public_key}\n",
            "Student configuration changed")
    require(metadata(folder / "Internal.plist") == EXPORT, "Unexpected export options")
    expected = json.loads((folder / "inputs.json").read_text())
    actual = {}
    for file in source.rglob("*"):
        require(not file.is_symlink(), "Indirect build input")
        rel = file.relative_to(source)
        if not file.is_file():
            continue
        if rel.parts[0] == "Written.xcodeproj" and (
                "xcuserdata" in rel.parts or rel.name == "contents.xcworkspacedata"):
            continue
        actual[rel.as_posix()] = sha256(file.read_bytes()).hexdigest()
    require(actual == expected and expected == manifest(inputs()), "Release inputs changed")
    return len(actual)


def command(folder, packages):
    args = student.build_command(folder / "Written.xcarchive", signed=True, sol=True)
    i = args.index("-archivePath")
    del args[i:i+2]
    args.remove("-quiet")
    require(args.pop() == "archive", "Unexpected build action")
    return [*args, "-packageCachePath", str(folder / "swiftpm"),
            "-derivedDataPath", str(folder / "DerivedData"),
            "-clonedSourcePackagesDirPath", str(packages),
            "-disableAutomaticPackageResolution", "-skipPackageUpdates",
            "COMPILER_INDEX_STORE_ENABLE=NO", "DSTROOT=" + str(folder / "Install"), "install"]


def properties(app):
    info = metadata(app / "Info.plist")
    binary = app / info["CFBundleExecutable"]
    signature = subprocess.check_output(["codesign", "-dv", "--verbose=4", str(app)],
                                        stderr=subprocess.STDOUT, text=True)
    signers = [row.partition("=")[2] for row in signature.splitlines() if row.startswith("Authority=")]
    require(signers and signers[0].startswith(("Apple Development:", "Apple Distribution:")),
            "Missing signing authority")
    architectures = subprocess.check_output(["xcrun", "lipo", "-archs", str(binary)], text=True).split()
    require(architectures == ["arm64"] and info["CFBundleSupportedPlatforms"] == ["iPhoneOS"],
            "Expected an arm64 iPhone app")
    return dict(ApplicationPath="Applications/" + app.name, Architectures=architectures,
                CFBundleIdentifier=info["CFBundleIdentifier"],
                CFBundleShortVersionString=info["CFBundleShortVersionString"],
                CFBundleVersion=info["CFBundleVersion"], SigningIdentity=signers[0], Team=student.TEAM)


def verify_product(archive):
    """Validate the exact copies that will go to Xcode's exporter."""
    student.verify_archive(archive, signed=True, sol=True)
    app = archive / "Products/Applications/Written.app"
    props = properties(app)
    for target in (app, app / "PlugIns/NotificationService.appex"):
        data = metadata(target / "Info.plist")
        require(data["CFBundleShortVersionString"] == props["CFBundleShortVersionString"],
                "Mismatched extension marketing version")
        ids = uuids(target / data["CFBundleExecutable"])
        require(ids and ids == uuids(archive / "dSYMs" / (target.name + ".dSYM")),
                "Missing or mismatched symbols")
    return props


def assemble(folder):
    """Copy the Xcode-signed installation and matching symbol bundles unchanged."""
    verify_inputs(folder)
    app = folder / "Install/Applications/Written.app"
    products = folder / "DerivedData/Build/Intermediates.noindex/ArchiveIntermediates/Written/BuildProductsPath"
    archive = folder / "Written.xcarchive"
    archive.mkdir()
    shutil.copytree(app, archive / "Products/Applications/Written.app", symlinks=True)
    for target in (app, app / "PlugIns/NotificationService.appex"):
        dsym = target.name + ".dSYM"
        shutil.copytree(products / "Release-iphoneos" / dsym, archive / "dSYMs" / dsym, symlinks=True)
    # Publish the archive manifest only after checking both copied signatures
    # and symbol pairs. Never inherit another build's distribution receipts.
    info = dict(ArchiveVersion=2, CreationDate=datetime.now(timezone.utc).replace(tzinfo=None),
                Name=app.stem, SchemeName=app.stem, ApplicationProperties=verify_product(archive))
    (archive / "Info.plist").write_bytes(plistlib.dumps(info))
    return archive


def verify(folder):
    count = verify_inputs(folder)
    archive = folder / "Written.xcarchive"
    info = metadata(archive / "Info.plist")
    require(info["ArchiveVersion"] == 2 and info["Name"] == info["SchemeName"] == "Written"
            and info["ApplicationProperties"] == verify_product(archive), "Archive metadata mismatch")
    print(f"Verified {count} inputs, student {student.SOL_VERSION}, both signatures and symbol pairs.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--packages", type=Path, help="Use a local SourcePackages cache for a fresh installation.")
    mode.add_argument("--verify", type=Path, help="Inspect an existing build folder without rebuilding.")
    args = parser.parse_args()
    if args.verify:
        return verify(args.verify.resolve())
    packages = args.packages.resolve()
    student.student_binding()
    require((packages / "checkouts").is_dir(), "Missing local dependency cache")
    folder = snapshot()
    print("Snapshot", folder, flush=True)
    verify_inputs(folder)
    with (folder / "install.log").open("xb") as log:
        subprocess.run(command(folder, packages), cwd=folder / "source", stdout=log,
                       stderr=subprocess.STDOUT, check=True)
    assemble(folder)
    verify(folder)


if __name__ == "__main__":
    main()
