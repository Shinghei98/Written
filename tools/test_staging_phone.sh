#!/bin/bash
# macOS, the campus worker Python dependencies and the pinned PGlite dist/index.js.
set -euo pipefail
cd "$(dirname "$0")/.."
export WRITTEN_PGLITE="${1:-${WRITTEN_PGLITE:-}}"
test -f "$WRITTEN_PGLITE" || { echo 'Pass PGlite dist/index.js or set WRITTEN_PGLITE.' >&2; exit 2; }
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-phone-check.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
cp WrittenStaging/checkerboard.jpg Written/Resources/{memory-sections,origin-art}.json "$scratch/"
swiftc -DDEBUG -DWRITTEN_INTERNAL_RECALL -DWRITTEN_STAGING \
    Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity,GardenPetSticker}.swift \
    WrittenStaging/StagingClient.swift tools/test_staging_phone.swift -o "$scratch/test"
"$scratch/test" "${PYTHON:-python3.12}"
