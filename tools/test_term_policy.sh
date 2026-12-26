#!/bin/bash
# Run offline from the pilot's Python environment. Optional argument: PGlite's dist/index.js.
set -eu
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-policy-test.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
export PYTHONPATH="tools:semantic/src${PYTHONPATH:+:$PYTHONPATH}"
python3.12 -B tools/compile_term_policy.py --check
python3.12 -B -m unittest test_term_policy test_direct_claims test_live_card_policy test_claim_review test_card_learning
tools/test_match_profile.sh
swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview}.swift \
    tools/test_claim_review.swift -o "$scratch/memories"
"$scratch/memories"
swiftc Written/Services/{PostgREST,MemoryHometown}.swift tools/test_memory_hometown.swift -o "$scratch/hometown"
"$scratch/hometown"
swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity,GardenMusicSticker}.swift \
    tools/test_garden_identity.swift -o "$scratch/garden"
"$scratch/garden"
swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity,GardenHobbySticker,HobbyVocabulary}.swift \
    tools/test_garden_hobby.swift -o "$scratch/hobby"
"$scratch/hobby"
swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity,GardenNotebook}.swift \
    tools/test_garden_notebook.swift -o "$scratch/notebook"
"$scratch/notebook"
swiftc -D WRITTEN_INTERNAL_RECALL Written/Views/GardenStickerLayout.swift \
    tools/test_garden_sticker_layout.swift -o "$scratch/sticker-layout"
"$scratch/sticker-layout"
swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity,GardenPetSticker}.swift \
    tools/test_garden_pet.swift -o "$scratch/pet"
"$scratch/pet"
node tools/test_match_profile_cache.mjs "$@"
