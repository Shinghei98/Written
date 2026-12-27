#!/bin/bash
# macOS Swift checks. No credentials, device or network needed.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-campus-client.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
common=(Written/Models/{BanList,Modality,TreeState,DistilledRecord}.swift
        Written/Services/{ChatGPTImport,ChatGPTDistiller,PendingPersonalityAnswers,PersonalityDeck,PhotoManifest,CampusProfile}.swift)
cloud=(-D WRITTEN_CAMPUS_PROFILE tools/test_campus_profile.swift)
if [[ "${1:-}" == --sql ]]; then
    : "${WRITTEN_PGLITE:?Set WRITTEN_PGLITE to the installed PGlite dist/index.js}"
    # Compile the app's private serializers without the UIKit, Keychain or
    # live URLSession dependencies of their enclosing production services.
    {
        echo 'import Foundation'
        echo 'enum UploadProbe {'
        sed -n -e '/^    private static func row(for record:/,/^    }/p' \
               -e '/^    private static func parseExtra(/,/^    }/p' Written/Services/SyncService.swift \
            | sed 's/private static func row/static func row/'
        echo 'static func marker(owner: String, build: String) throws -> Data {'
        sed -n '/let data = try JSONSerialization.data(withJSONObject: \[/,/options: \[.sortedKeys\])/p' \
            Written/Services/InternalImport.swift
        echo 'return data'
        echo '} }'
    } > "$scratch/UploadProbe.swift"
    cloud+=(-D WRITTEN_CAMPUS_SQL tools/test_campus_profile_wire.swift "$scratch/UploadProbe.swift")
elif [[ $# -ne 0 ]]; then
    echo "Usage: $0 [--sql]" >&2
    exit 2
fi
swiftc -D WRITTEN_INTERNAL_RECALL "${common[@]}" "${cloud[@]}" -o "$scratch/cloud"
"$scratch/cloud"
swiftc -D WRITTEN_CAMPUS_STUDENT "${common[@]}" "${cloud[@]}" \
    Written/AppConfig.swift Written/Services/CampusEnrollment.swift -o "$scratch/student"
"$scratch/student"

# Each wrong set of build flags must fail specifically at a campus guard.
reject_flags() {
    if swiftc -typecheck "$@" Written/Services/CampusProfile.swift >"$scratch/invalid" 2>&1 ||
       ! grep -Eq "error: (Student campus builds require|Choose an internal or student campus build)" "$scratch/invalid"; then
        cat "$scratch/invalid" >&2
        echo "Expected invalid campus flags to fail: $*" >&2
        exit 1
    fi
}
reject_flags -D WRITTEN_CAMPUS_PROFILE
reject_flags -D WRITTEN_CAMPUS_STUDENT
for incompatible in DEBUG WRITTEN_STAGING WRITTEN_INTERNAL_RECALL WRITTEN_PHONE_TIMING WRITTEN_PHOTO_TIMING WRITTEN_PHOTO_SAMPLE; do
    reject_flags -D WRITTEN_CAMPUS_PROFILE -D WRITTEN_CAMPUS_STUDENT -D "$incompatible"
done
echo "PASS: student and campus compilation boundaries."

swiftc -D WRITTEN_INTERNAL_RECALL "${common[@]}" tools/test_personality_analysis.swift -o "$scratch/existing"
"$scratch/existing"
if [[ "${1:-}" == --sql ]]; then
    export WRITTEN_CAMPUS_WIRE="$scratch/ios.json"
    "$scratch/cloud" --sql > "$WRITTEN_CAMPUS_WIRE"
    "$scratch/student" --sql > "$scratch/student.json"
    export PYTHONPATH=.:tools:semantic/src:aws/campus:aws/campus/inference:aws/campus/profile:aws/campus/artflow:aws/campus/integration
    export AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61
    "${PYTHON:-python3.12}" -B -m unittest -v test_ios_import
    WRITTEN_CAMPUS_WIRE="$scratch/student.json" "${PYTHON:-python3.12}" -B -m unittest -v test_ios_import
fi
