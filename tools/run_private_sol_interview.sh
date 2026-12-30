#!/bin/bash
# --mock runs offline on macOS unless a booted simulator is selected.
# --live requires an explicit simulator, a fresh interview, and the absolute
# path to the owner-only file containing the pairing code. Never pass a token.
set -euo pipefail
umask 077
repo="$(cd "$(dirname "$0")/.." && pwd)"

usage() {
    echo "Usage: $0 --mock [--set DEVICES] [--device UDID]" >&2
    echo "       $0 --live /path/to/pairing-file [--set DEVICES] --device UDID" >&2
    exit 2
}

mode="${1:-}"
case "$mode" in
    --mock) shift ;;
    --live) [[ "${2:-}" == /* ]] || usage; pairing="$2"; shift 2 ;;
    *) usage ;;
esac

device=""
device_options=()
while (( $# )); do
    (( $# >= 2 )) || usage
    case "$1" in
        --set) [[ -d "$2" ]] || usage; device_options=(--set "$2") ;;
        --device) [[ "$2" =~ ^[A-Fa-f0-9-]{36}$ ]] || usage; device="$2" ;;
        *) usage ;;
    esac
    shift 2
done
if [[ "$mode" == --live ]] || (( ${#device_options[@]} )); then
    [[ -n "$device" ]] || usage
fi

scratch=$(mktemp -d "${TMPDIR:-/tmp}/private-sol-interview.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
sources=("$repo/Written/Services/PrivateSolModel.swift"
         "$repo/Written/Services/PrivateSolDeck.swift"
         "$repo/tools/private_sol_interview.swift")
flags=(-O -strict-concurrency=complete -warnings-as-errors -D WRITTEN_PRIVATE_SOL
       -module-cache-path "${CLANG_MODULE_CACHE_PATH:-$scratch/modules}")
if [[ "$mode" == --live ]]; then
    flags+=(-D PRIVATE_SOL_LIVE)
else
    sources+=("$repo/tools/test_private_sol_model.swift")
    printf 'synthetic\n' > "$scratch/pairing"
    printf 'synthetic\n' > "$scratch/public"
    chmod 0644 "$scratch/public"
    ln -s "$scratch/pairing" "$scratch/link"
fi
if [[ -z "$device" ]]; then
    xcrun swiftc "${flags[@]}" "${sources[@]}" -o "$scratch/interview"
    "$scratch/interview" "$scratch"
    test -s "$scratch/metrics.json"
    exit
fi

sdk=$(xcrun --sdk iphonesimulator --show-sdk-path)
xcrun --sdk iphonesimulator swiftc -sdk "$sdk" -target "$(uname -m)-apple-ios16.0-simulator" \
    "${flags[@]}" "${sources[@]}" -o "$scratch/interview"
simctl=(xcrun simctl)
if (( ${#device_options[@]} )); then simctl+=("${device_options[@]}"); fi
simctl+=(spawn "$device" "$scratch/interview")
if [[ "$mode" == --live ]]; then
    output="$repo/out/private-sol-flight"
    git -C "$repo" check-ignore --quiet out/private-sol-flight/interview/metrics.json
    mkdir -p "$output"
    metrics="$(mktemp -d "$output/interview.XXXXXXXX")/metrics.json"
    echo "Sanitized metrics will be written to $metrics"
    "${simctl[@]}" --live "$pairing" "$metrics"
    test -s "$metrics"
else
    "${simctl[@]}" "$scratch"
    test -s "$scratch/metrics.json"
fi
