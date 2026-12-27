#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-staging-device.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
swiftc -DDEBUG -DWRITTEN_STAGING -DWRITTEN_INTERNAL_RECALL \
    Written/Models/{Modality,TreeState,DistilledRecord}.swift \
    Written/Services/{GrowNotifications,ClaimReview,TermPolicy,ReviewedTerms,GardenIdentity,GardenMusicSticker,GardenHobbySticker,HobbyVocabulary}.swift \
    WrittenStaging/{StagingPresentationConfig,StagingGrowCheck,StagingStickerCheck}.swift \
    tools/test_staging_device_checks.swift -o "$scratch/test"
"$scratch/test"
