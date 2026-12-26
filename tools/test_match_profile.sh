#!/bin/bash
# Pass --rank to score an offline array of MatchHighlights.Signal on stdin.
set -eu
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-match-test.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
# Use the production nested model types, without the network methods of DiscoveryService.
sed '/private(set) var lastError/,$d' Written/Services/DiscoveryService.swift > "$scratch/Types.swift"
echo '}' >> "$scratch/Types.swift"
swiftc -swift-version 5 -parse-as-library -module-cache-path "${CLANG_MODULE_CACHE_PATH:-$scratch/modules}" \
  "$scratch/Types.swift" Written/Services/{TermPolicy,ReviewedTerms,MatchProfileService,MatchHighlights,BioComposer,SemanticSurfaceService,MusicHighlights}.swift \
  tools/test_match_profile.swift -o "$scratch/check"
"$scratch/check" "$@"
