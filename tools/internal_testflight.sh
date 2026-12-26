#!/bin/bash
# Internal pilot only. Without --upload this never sends a build to Apple.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
mode=${1:---check}
case "$mode" in
  --check|--archive|--upload) ;;
  *) echo "Usage: $0 [--check|--archive|--upload]" >&2; exit 2 ;;
esac
project=Written.xcodeproj
plist="$project/project.pbxproj"
version=$(awk '/CURRENT_PROJECT_VERSION = / {gsub(";", "", $3); print $3}' "$plist" | sort -u)
team=$(awk '/DEVELOPMENT_TEAM = / {gsub(";", "", $3); print $3}' "$plist" | sort -u)
[[ "$version" =~ ^[0-9]+$ && "$team" == 947DHTL37S ]] || {
  echo "Check build numbers and signing teams across all targets." >&2
  exit 1
}
plutil -lint "$plist" Written-Info.plist
if [[ -n "$(git status --porcelain -- Written Written.xcodeproj Written-Info.plist Written.entitlements ShareToWritten NotificationService)" ]]; then
  echo "Commit or resolve pending iOS changes before archiving." >&2
  exit 1
fi
echo "Written internal build $version from $(git rev-parse --short HEAD)"
[[ "$mode" != --check ]] || exit 0

out=$(mktemp -d "${TMPDIR:-/tmp}/written-internal-$version.XXXXXXXX")
archive="$out/Written.xcarchive"
echo "Release logs and archive in $out"
echo "Archiving Written with internal recall enabled…"
xcodebuild -project "$project" -scheme Written -configuration Release \
  -destination 'generic/platform=iOS' -onlyUsePackageVersionsFromResolvedFile \
  -allowProvisioningUpdates -archivePath "$archive" \
  'SWIFT_ACTIVE_COMPILATION_CONDITIONS=$(inherited) WRITTEN_INTERNAL_RECALL' \
  archive >"$out/archive.log" 2>&1 || { tail -25 "$out/archive.log" >&2; exit 1; }

python3 - "$out" "$version" "$team" <<'PY'
from pathlib import Path
import plistlib, subprocess, sys

root, version, team = Path(sys.argv[1]), *sys.argv[2:]
app = root / "Written.xcarchive/Products/Applications/Written.app"
bundle = "com.written.datingapp"
for suffix in ("", "ShareToWritten", "NotificationService"):
    target = app / "PlugIns" / (suffix + ".appex") if suffix else app
    info = plistlib.loads((target / "Info.plist").read_bytes())
    expected = bundle + "." + suffix if suffix else bundle
    if info["CFBundleIdentifier"] != expected or str(info["CFBundleVersion"]) != version:
        sys.exit(f"Unexpected bundle or version in {target.name}")
    if not suffix and (info.get("WrittenReviewerPhone") or info.get("WrittenReviewerCode")
                       or not info.get("WrittenXNativeClientID") or "$(" in info["WrittenXNativeClientID"]):
        sys.exit("Check reviewer and X settings before distributing.")
    subprocess.run(["codesign", "--verify", "--strict", "--deep", str(target)], check=True)
binary = (app / "Written").read_bytes()
if b"set_grow_notification" not in binary or b"request_personality_analysis" not in binary:
    sys.exit("Missing Grow or internal Personality support.")
if b"request_campus_profile" in binary or b"written-photo-timing.csv" in binary:
    sys.exit("Unexpected campus route or photo timing harness.")
options = dict(method="app-store-connect", destination="upload", teamID=team,
               testFlightInternalTestingOnly=True, manageAppVersionAndBuildNumber=False,
               signingStyle="automatic", uploadSymbols=True)
(root / "ExportOptions.plist").write_bytes(plistlib.dumps(options))
PY
echo "Verified the internal archive and both extensions."
[[ "$mode" == --upload ]] || exit 0
xcodebuild -exportArchive -archivePath "$archive" -exportPath "$out/export" \
  -exportOptionsPlist "$out/ExportOptions.plist" -allowProvisioningUpdates \
  2>&1 | tee "$out/upload.log"
