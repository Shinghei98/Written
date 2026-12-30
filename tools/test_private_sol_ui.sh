#!/bin/bash
# Local UI replay. Arguments are the existing simulator build's Assets.car
# and an owner-only JSON array of delivery envelopes. This creates its own
# simulator, starts no account services, and saves only aggregate checks.
set -euo pipefail
umask 077
repo="$(cd "$(dirname "$0")/.." && pwd)"
[[ $# -eq 2 && -f "$1" && -f "$2" && ! -L "$2" ]] || exit 2
[[ $(stat -f '%Lp' "$2") == 600 && -O "$2" ]] || exit 2
cd "$repo"
git check-ignore --quiet out/private-sol-flight/replay-ui/metrics.json
mkdir -p out/private-sol-flight
run=$(mktemp -d "$repo/out/private-sol-flight/replay-ui.XXXXXXXX")
app="$run/Replayer.app"
mkdir "$app" "$run/devices"
cp "$1" "$app/Assets.car"
cp Written/Resources/Fonts/Quicksand-Regular.ttf "$app/"
python3 -IB - "$app/Info.plist" <<'PY'
import plistlib,sys
config = dict(CFBundleName="Replayer", CFBundleIdentifier="local.written.private.replay",
              CFBundleVersion="1", CFBundleShortVersionString="1.0",
              CFBundleSupportedPlatforms=["iPhoneSimulator"], CFBundleExecutable="Replayer",
              CFBundlePackageType="APPL", MinimumOSVersion="16.0", UIDeviceFamily=[1], UILaunchScreen={})
with open(sys.argv[1], "wb") as out:
    plistlib.dump(config, out)
PY

sdk=$(xcrun --sdk iphonesimulator --show-sdk-path)
xcrun --sdk iphonesimulator swiftc -sdk "$sdk" -target "$(uname -m)-apple-ios16.0-simulator" \
    -module-cache-path "${CLANG_MODULE_CACHE_PATH:-$run/modules}" -D WRITTEN_PRIVATE_SOL \
    Written/Services/PrivateSol{Model,Deck}.swift Written/Views/{PrivateSolGrowView,BrandFont}.swift \
    tools/private_sol_ui_replay.swift -o "$app/Replayer"

replay_simulator() { xcrun simctl --set "$run/devices" "$@"; }
device=$(replay_simulator create PrivateReplay \
    "com.apple.CoreSimulator.SimDeviceType.${REPLAY_DEVICE:-iPhone-18-Pro}" \
    "com.apple.CoreSimulator.SimRuntime.${REPLAY_RUNTIME:-iOS-27-0}")
cleanup_replay() {
    replay_simulator shutdown "$device" >/dev/null 2>&1 || true
    replay_simulator delete "$device" >/dev/null
}
trap cleanup_replay EXIT
replay_simulator bootstatus "$device" -b >/dev/null
replay_simulator install "$device" "$app"
bundle=local.written.private.replay
store=$(replay_simulator get_app_container "$device" "$bundle" data)/Documents
install -m 600 "$2" "$store/decks.json"
replay_simulator launch "$device" "$bundle" -UIAccessibilityEnabled YES >/dev/null
for _ in {1..240}; do
    if [[ -f "$store/metrics.json" ]] && grep -Eq 'finished|failedLine' "$store/metrics.json"; then
        cp "$store/metrics.json" "$run/metrics.json"
        echo "Aggregate checks: $run/metrics.json"
        cat "$run/metrics.json"
        echo
        grep -q 'finished' "$run/metrics.json"
        exit
    fi
    sleep 1
done
echo "Replay timed out." >&2
exit 1
