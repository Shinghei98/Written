#!/bin/bash
# Compile on macOS. Does not contact APNs, request permission or post any alert.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-grow.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
common=(Written/Models/{BanList,Modality,TreeState,DistilledRecord}.swift
        Written/Services/{ChatGPTImport,ChatGPTDistiller,PendingPersonalityAnswers,PersonalityDeck,GrowNotifications,NotificationRouter}.swift
        tools/test_grow_notifications.swift)
swiftc "${common[@]}" -o "$scratch/public"
"$scratch/public"
swiftc -D WRITTEN_INTERNAL_RECALL "${common[@]}" -o "$scratch/internal"
"$scratch/internal"
swiftc -D WRITTEN_INTERNAL_RECALL -D WRITTEN_CAMPUS_PROFILE "${common[@]}" \
    Written/Services/CampusProfile.swift -o "$scratch/cloud"
"$scratch/cloud"
swiftc -D WRITTEN_CAMPUS_STUDENT -D WRITTEN_CAMPUS_PROFILE "${common[@]}" \
    Written/Services/CampusProfile.swift -o "$scratch/student"
"$scratch/student"
