#!/bin/bash
# Internal TestFlight only. Campus is a separate binary, never the default.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
usage() { echo "Usage: $0 [--campus] [--check|--archive|--upload]" >&2; exit 2; }
route=legacy
conditions='$(inherited) WRITTEN_INTERNAL_RECALL'
if [[ "${1:-}" == --campus ]]; then
  route=campus
  conditions+=' WRITTEN_CAMPUS_PROFILE'
  shift
fi
[[ $# -le 1 ]] || usage
mode=${1:---check}
case "$mode" in
  --check|--archive|--upload) ;;
  *) usage ;;
esac
project=Written.xcodeproj
plist="$project/project.pbxproj"
version=$(awk '/CURRENT_PROJECT_VERSION = / {gsub(";", "", $3); print $3}' "$plist" | sort -u)
team=$(awk '/DEVELOPMENT_TEAM = / {gsub(";", "", $3); print $3}' "$plist" | sort -u)
[[ "$version" =~ ^[0-9]+$ && "$team" == 947DHTL37S ]] || {
  echo "Check build numbers and signing teams across all targets." >&2
  exit 1
}
if [[ "$route" == campus ]]; then
  # Pin the two identities. An older wrapper must not silently claim a new build number.
  [[ "$version" == 89 ]] || { echo "Review the campus build number before release." >&2; exit 1; }
  version=91
fi
plutil -lint "$plist" Written-Info.plist
echo "Written internal $route build $version from $(git rev-parse --short HEAD)"
echo "Compilation conditions: $conditions"
if [[ -n "$(git status --porcelain -- Written Written.xcodeproj Written-Info.plist Written.entitlements ShareToWritten NotificationService tools/internal_testflight.sh)" ]]; then
  echo "Commit or resolve pending iOS changes before archiving." >&2
  exit 1
fi
[[ "$mode" != --check ]] || exit 0
out=$(mktemp -d "${TMPDIR:-/tmp}/written-internal-$version.XXXXXXXX")
archive="$out/Written.xcarchive"
echo "Release logs and archive in $out"
echo "Archiving Written with internal recall enabled…"
xcodebuild -project "$project" -scheme Written -configuration Release \
  -destination 'generic/platform=iOS' -onlyUsePackageVersionsFromResolvedFile \
  -allowProvisioningUpdates -archivePath "$archive" \
  "CURRENT_PROJECT_VERSION=$version" "SWIFT_ACTIVE_COMPILATION_CONDITIONS=$conditions" \
  archive >"$out/archive.log" 2>&1 || { tail -25 "$out/archive.log" >&2; exit 1; }

python3 - "$out" "$version" "$team" "$route" <<'PY'
from pathlib import Path
import plistlib, subprocess, sys

root, version, team, route = Path(sys.argv[1]), *sys.argv[2:]
app = root / "Written.xcarchive/Products/Applications/Written.app"
bundle = "com.written.datingapp"
# The share composer has been intentionally excluded since build 25.
if {p.name for p in (app / "PlugIns").glob("*.appex")} != {"NotificationService.appex"}:
    sys.exit("Unexpected embedded extensions. Expected only NotificationService.")
for suffix in ("", "NotificationService"):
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
legacy = (b"request_personality_analysis",)
campus = (b"request_campus_profile", b"campus_profile_status", b"revoke_campus_profile", b"campus-profile-us-v1")
required, forbidden = (campus, legacy) if route == "campus" else (legacy, campus)
if any(marker not in binary for marker in required + (b"set_grow_notification",)):
    sys.exit(f"Missing Grow or {route} Personality support.")
if any(marker in binary for marker in forbidden + (b"written-photo-timing.csv",)):
    sys.exit(f"Unexpected Personality route or photo timing harness in {route} build.")
if route == "campus":
    if b"com.instagram.sharedSticker.backgroundImage" not in binary:
        sys.exit("Campus archive is missing the Story handoff.")
    if any(marker in binary for marker in (b"written-toon-", b"stickers.purchase", b"stickers.notebookOffer",
                                           b"sticker_share_checkout", b"functions/v1/sticker-checkout")):
        sys.exit("Campus archive includes an order or prepared sticker path.")
options = dict(method="app-store-connect", destination="upload", teamID=team,
               testFlightInternalTestingOnly=True, manageAppVersionAndBuildNumber=False,
               signingStyle="automatic", uploadSymbols=True)
(root / "ExportOptions.plist").write_bytes(plistlib.dumps(options))
PY
echo "Verified the internal archive and its notification extension."
[[ "$mode" == --upload ]] || exit 0
xcodebuild -exportArchive -archivePath "$archive" -exportPath "$out/export" \
  -exportOptionsPlist "$out/ExportOptions.plist" -allowProvisioningUpdates \
  2>&1 | tee "$out/upload.log"
