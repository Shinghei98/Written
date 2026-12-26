#!/bin/bash
# Offline macOS checks. No user pictures, model calls or credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/origin-print.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
reference=Written/Assets.xcassets/GardenStampHongKong.imageset/stamp.png
tool="$scratch/finish"
swiftc -module-cache-path "$scratch/modules" tools/finish_origin_art.swift -o "$tool"
swiftc -module-cache-path "$scratch/modules" .agents/skills/written-origin-stamp/scripts/finish.swift -o "$scratch/original"

# Confirm the same transparent perforations, paper size, colors and inner crop.
for fixture in Written/Assets.xcassets/GardenStamp*.imageset/stamp.png; do
    name=$(basename "$(dirname "$fixture")" .imageset)
    title=$(printf "%s" "$name" | sed -E 's/^GardenStamp(_[A-Z]{2}_)?//;s/([a-z])([A-Z])/\1 \2/g;s/_/ /g')
    "$tool" "$fixture" "$scratch/finished.png" "$title" "$reference" 21 23 342 530 --label-reviewed
    "$scratch/original" "$fixture" "$scratch/base.png" 21 23 342 530
    cmp "$scratch/finished.png" "$scratch/base.png"
done

cat > "$scratch/make.swift" <<'SWIFT'
import CoreGraphics
import Foundation
import ImageIO

// Deliberately broken inputs. No text in any of these.
func make(_ file: String, width: Int = 600, height: Int = 900) {
    let canvas = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
        bytesPerRow: 4 * width, space: CGColorSpace(name: CGColorSpace.sRGB)!,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let rect = CGRect(x: 0, y: 0, width: width, height: height)
    canvas.setFillColor(red: 0, green: 0.25, blue: 0.3, alpha: 1)
    canvas.fill(rect)
    if file != "flat" {
        canvas.setFillColor(red: 0.96, green: 0.4, blue: 0.13, alpha: 1)
        canvas.fill(CGRect(x: 0, y: rect.midY, width: rect.width, height: rect.height / 2))
    }
    if file == "framed" {
        canvas.setStrokeColor(red: 1, green: 1, blue: 1, alpha: 1)
        canvas.stroke(rect, width: 30)
    }
    let url = URL(fileURLWithPath: file + ".png")
    let output = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil)!
    CGImageDestinationAddImage(output, canvas.makeImage()!, nil)
    precondition(CGImageDestinationFinalize(output))
}
make("flat")
make("framed")
make("untitled")
make("square", height: 600)
make("thumbnail", width: 60, height: 90)
SWIFT
(cd "$scratch" && swiftc -module-cache-path "$scratch/modules" make.swift -o make && ./make)

expect_failure() {
    local code="$1" input="$2"
    shift 2
    if "$tool" "$input" "$scratch/rejected.png" "Other City" "$reference" "$@" 2>"$scratch/status"; then
        echo "Unexpected acceptance, wanted $code" >&2
        exit 1
    fi
    test "$(tail -1 "$scratch/status")" = "$code"
    test ! -e "$scratch/rejected.png"
}
printf 'broken' > "$scratch/broken.png"
expect_failure invalid-png "$scratch/broken.png"
expect_failure invalid-png "$scratch/thumbnail.png"
expect_failure invalid-crop "$reference" 21 23 9223372036854775807 530
expect_failure wrong-proportions "$scratch/square.png" --label-reviewed
expect_failure transparent-print "$reference" --label-reviewed
expect_failure border-in-print "$scratch/framed.png" --label-reviewed
expect_failure palette-mismatch "$scratch/flat.png" --label-reviewed
expect_failure label-missing "$scratch/untitled.png" --label-reviewed

# The sandbox on some build hosts cannot allocate a Vision pixel buffer.
# Distinguish that from a failed reading. Neither may create an automatic PNG.
if "$tool" "$reference" "$scratch/verified.png" 'Hong Kong' "$reference" 21 23 342 530 2>"$scratch/status"; then
    expect_failure label-mismatch "$reference" 21 23 342 530
else
    test "$(tail -1 "$scratch/status")" = ocr-unavailable
    test ! -e "$scratch/verified.png"
    echo 'Vision unavailable. Automatic publication blocked as expected.'
fi
echo 'Origin print finishing checks passed.'
