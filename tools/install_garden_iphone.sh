#!/bin/bash
# Run locally on the Mac paired with the iPhone. Never run in public CI.
set -euo pipefail
cd "$(dirname "$0")/.."

die() { echo "$*" >&2; exit 1; }
[[ $# -le 1 ]] || die "Usage: $0 [iPhone-UDID]"
[[ "$(uname -s)" == Darwin ]] || die "Run this on your Mac with Xcode and your iPhone connected."
if [[ -z "${DEVELOPER_DIR:-}" && -d /Applications/Xcode.app/Contents/Developer ]] &&
   ! xcrun --find devicectl >/dev/null 2>&1; then
    export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
fi
xcrun --find devicectl >/dev/null 2>&1 || die "Open a current Xcode and finish installing the iOS components."
[[ -d Written.xcodeproj && -f Written/Views/GardenFilm.swift ]] || die "The Written garden checkout is incomplete."

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
echo "Looking for your unlocked, trusted iPhone…"
xcrun xcdevice list --timeout 6 > "$work/devices.json"
phone=$(python3 - "$work/devices.json" "${1:-}" <<'PY'
import json, re, sys

with open(sys.argv[1]) as stream:
    devices = json.load(stream)
target = sys.argv[2]
phones = {
    device["identifier"] for device in devices
    if device.get("simulator") is False and device.get("available") is True
    and device.get("platform") == "com.apple.platform.iphoneos"
    and device.get("modelCode", "").startswith("iPhone")
    and re.fullmatch(r"[0-9a-fA-F-]+", device.get("identifier", ""))
    and (device["identifier"] == target if target else device.get("interface") == "usb")
}
if not phones:
    sys.exit("No matching iPhone ready. Connect via USB, unlock, trust this Mac and check Xcode > Window > Devices and Simulators for pairing or Developer Mode prompts.")
if len(phones) != 1:
    sys.exit("Several iPhones are connected. Disconnect the others or pass one device identifier as the argument.")
print(phones.pop())
PY
)

echo "Building the internal Written app with your Mac’s Xcode account…"
if ! xcodebuild -quiet -project Written.xcodeproj -scheme Written -configuration Debug \
    -destination "platform=iOS,id=$phone" -derivedDataPath "$work/Build" \
    -allowProvisioningUpdates 'SWIFT_ACTIVE_COMPILATION_CONDITIONS=$(inherited) DEBUG WRITTEN_INTERNAL_RECALL' build; then
    die "Build failed before installation. Check the Xcode errors above and the Written team under Signing & Capabilities."
fi

app="$work/Build/Build/Products/Debug-iphoneos/Written.app"
bundle=com.written.datingapp
python3 - "$app/Info.plist" "$bundle" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as stream:
    if plistlib.load(stream).get("CFBundleIdentifier") != sys.argv[2]:
        sys.exit("Unexpected app identifier. Installation stopped.")
PY
for name in GardenFilm.mp4 GardenAperture.png GardenPlacement.json; do
    [[ -s "$app/$name" ]] || die "Missing $name from Written.app. Installation stopped."
done
codesign --verify --deep --strict "$app"

echo "Installing the signed build over Written on the selected iPhone…"
xcrun devicectl device install app --device "$phone" "$app" || die "Installation failed. Check pairing and signing in Xcode."
xcrun devicectl device process launch --device "$phone" "$bundle" || die "Installed. Unlock the iPhone and open Written manually."
echo "Written launched. In Grow, tap Reveal on a completed flower, then tap the rose."
