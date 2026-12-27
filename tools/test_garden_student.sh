#!/bin/bash
# Offline macOS regressions for the student build, without an internal recall flag.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-student-garden.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
flags=(-D WRITTEN_CAMPUS_PROFILE -D WRITTEN_CAMPUS_STUDENT)
common=(Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity}.swift)
for check in identity hobby notebook pet sticker_layout; do
    case "$check" in
        identity) files=("${common[@]}" Written/Services/GardenMusicSticker.swift) ;;
        hobby) files=("${common[@]}" Written/Services/{GardenHobbySticker,HobbyVocabulary}.swift) ;;
        notebook) files=("${common[@]}" Written/Services/GardenNotebook.swift) ;;
        pet) files=("${common[@]}" Written/Services/GardenPetSticker.swift) ;;
        sticker_layout) files=(Written/Views/GardenStickerLayout.swift) ;;
    esac
    swiftc "${flags[@]}" "${files[@]}" "tools/test_garden_$check.swift" -o "$scratch/$check"
    "$scratch/$check"
done

# Exercise the actual footer against SwiftUI on the Mac without an iOS
# scene, account, or pet status request.
{
    echo 'import SwiftUI'
    sed -n '/^struct NotebookControlArea</,/^}/p' Written/Views/GardenCardReveal.swift
} > "$scratch/NotebookControlArea.swift"
swiftc "${flags[@]}" Written/Views/GardenStickerLayout.swift "$scratch/NotebookControlArea.swift" \
    tools/test_garden_notebook_alignment.swift -o "$scratch/alignment"
"$scratch/alignment"

# Demonstrate that the earlier local JSON / PNG reader is excluded from both
# campus builds without reading or modifying any real Application Support file.
prep=Written/Services/GardenStickerPreparation.swift
swiftc -D WRITTEN_INTERNAL_RECALL -emit-silgen "$prep" > "$scratch/legacy.sil"
grep -q 'written-toon-' "$scratch/legacy.sil"
for variant in WRITTEN_INTERNAL_RECALL WRITTEN_CAMPUS_STUDENT; do
    swiftc -D WRITTEN_CAMPUS_PROFILE -D "$variant" -emit-silgen "$prep" > "$scratch/campus.sil"
    if grep -q 'written-toon-' "$scratch/campus.sil"; then
        echo "A prepared image can still override the live notebook" >&2
        exit 1
    fi
done
echo "PASS legacy preloaded sticker files stay out of both campus builds"

# Keep the actual handoff method. Replace UIKit and Bundle at the boundary.
{
    echo 'import Foundation'
    echo '@MainActor enum GardenStickerExport {'
    sed -n '/^    static func openInstagram(/,/^    }/p' Written/Views/GardenStickerExport.swift
    echo '}'
} > "$scratch/Handoff.swift"
swiftc "${flags[@]}" "$scratch/Handoff.swift" tools/test_garden_export.swift -o "$scratch/export"
"$scratch/export"
