#!/bin/bash
# The real upload queue and manifest use synthetic assets only. Trap every call
# to the retired ingestion endpoint before an account or token could be read.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-campus-transfers.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
for variant in public internal campus student; do
    case "$variant" in
        public) flags=(-O) ;;
        internal) flags=(-D DEBUG -D WRITTEN_INTERNAL_RECALL) ;;
        campus) flags=(-D WRITTEN_INTERNAL_RECALL -D WRITTEN_CAMPUS_PROFILE) ;;
        student) flags=(-D WRITTEN_CAMPUS_PROFILE -D WRITTEN_CAMPUS_STUDENT) ;;
    esac
    swiftc "${flags[@]}" Written/AppConfig.swift Written/Services/SemanticIngestionService.swift \
        tools/test_legacy_ingestion.swift -o "$scratch/transport"
    "$scratch/transport"
done
# Exercise a large underlying library without allowing selection of that library.
# The enrollment tests enforce the independent 25-photo limit for student uploads.
swiftc "${flags[@]}" Written/Services/PhotoTransferQueue.swift tools/test_photo_transfer_queue.swift -o "$scratch/queue"
"$scratch/queue"
swiftc "${flags[@]}" Written/Services/PhotoManifest.swift tools/test_photo_manifest.swift -o "$scratch/manifest"
"$scratch/manifest"
