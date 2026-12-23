#!/bin/bash
# Offline identity fixtures and unsigned simulator build. No account or phone.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
xcrun swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/ClaimReview.swift \
    Written/Services/GardenIdentity.swift tools/test_garden_identity.swift \
    -o "$scratch/test-garden"
"$scratch/test-garden"
xcodebuild -quiet -project Written.xcodeproj -scheme Written -configuration Debug \
    -destination 'generic/platform=iOS Simulator' -derivedDataPath "$scratch/Build" \
    CODE_SIGNING_ALLOWED=NO 'SWIFT_ACTIVE_COMPILATION_CONDITIONS=$(inherited) WRITTEN_INTERNAL_RECALL' build
app="$scratch/Build/Build/Products/Debug-iphonesimulator/Written.app"
for name in GardenFilm.mp4 GardenAperture.png GardenPlacement.json; do
    test -s "$app/$name" || { echo "Missing $name from Written.app" >&2; exit 1; }
done
