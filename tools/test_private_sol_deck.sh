#!/bin/bash
# Optional argument: JSON array of wire deliveries, or "-" for standard input.
set -euo pipefail
umask 077
repo="$(cd "$(dirname "$0")/.." && pwd)"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-sol-native.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
swiftc -O -D WRITTEN_PRIVATE_SOL "$repo/Written/Services/PrivateSolDeck.swift" \
    "$repo/tools/test_private_sol_deck.swift" -o "$scratch/decks"
"$scratch/decks" "$@"
