#!/bin/bash
# Swift client contract only. No app install, credentials or network.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-anchors.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
swiftc -D WRITTEN_CAMPUS_PROFILE -D WRITTEN_CAMPUS_STUDENT -D WRITTEN_CAMPUS_ANCHORS \
    Written/Models/{BanList,Modality,TreeState,DistilledRecord}.swift Written/AppConfig.swift \
    Written/Services/{ChatGPTImport,ChatGPTDistiller,PendingPersonalityAnswers,PersonalityDeck,PhotoManifest,CampusProfile,CampusEnrollment,CampusAnchors}.swift \
    tools/test_campus_anchors_ios.swift -o "$scratch/student"
"$scratch/student"
