#!/usr/bin/env python3
"""Convert the sapling artwork SVG into the compact path file the app warps.

    python3 -I tools/sapling_art_paths.py <written-plant-stage-4b-simple-veins.svg> \
        Written/Views/Tree/SaplingArtPaths.bin

The garden's stage 5 is the designer's drawing, drawn as-is from its PDF. On the
climb from stage 4 the app also draws the *same drawing's paths*, warped from the
canopy's layout back to its own, so plant and drawing share one shape at every
frame and the cross-fade between them blends style rather than position
(`SaplingWarp`, `WarpedSaplingArt`). This file is those paths: every `<path>` of
the two ink layers with its translate applied, its fill, and the two even-odd
clips, in absolute art units (1254 x 1142). The ivory background rect is left
out, as it is from the PDF.

Format, little-endian:
    b"SAP1", u32 layer count, then per layer:
    u8 role (0 ink clip, 1 leaf clip, 2 ink fill, 3 vein fill),
    u32 colour 0xRRGGBBAA (0 for clips), u8 even-odd,
    u32 op count, u32 float count, ops (u8: 0 M, 1 L, 2 C, 3 Z), floats (f32).
"""
import re
import struct
import sys
import xml.etree.ElementTree as ET

NS = "{http://www.w3.org/2000/svg}"
TOKEN = re.compile(r"[MLCZ]|-?\d*\.?\d+(?:e-?\d+)?")


def parse_d(d, dx=0.0, dy=0.0):
    ops, floats = [], []
    tokens = TOKEN.findall(d)
    i = 0
    cmd = None
    counts = {"M": 2, "L": 2, "C": 6, "Z": 0}
    codes = {"M": 0, "L": 1, "C": 2, "Z": 3}
    while i < len(tokens):
        t = tokens[i]
        if t in counts:
            cmd = t
            i += 1
            if cmd == "Z":
                ops.append(3)
                continue
        n = counts[cmd]
        values = [float(v) for v in tokens[i:i + n]]
        i += n
        ops.append(codes[cmd])
        for k in range(0, n, 2):
            floats += [values[k] + dx, values[k + 1] + dy]
        if cmd == "M":
            cmd = "L"  # implicit lineto after a moveto
    return ops, floats


def translate(el):
    m = re.match(r"translate\(([-\d.]+)[ ,]+([-\d.]+)\)", el.get("transform", ""))
    return (float(m.group(1)), float(m.group(2))) if m else (0.0, 0.0)


def colour(hexstr):
    h = hexstr.lstrip("#")
    return (int(h, 16) << 8) | 0xFF


def main(src, dst):
    root = ET.parse(src).getroot()
    layers = []
    for clip in root.iter(NS + "clipPath"):
        role = 0 if clip.get("id") == "ink-without-old-veins" else 1
        for p in clip.iter(NS + "path"):
            ops, floats = parse_d(p.get("d"), *translate(p))
            layers.append((role, 0, 1, ops, floats))
    for group in root.findall(NS + "g"):
        role = 2 if group.get("id") == "original-ink" else 3
        for sub in group.iter(NS + "g"):
            fill = sub.get("fill")
            for p in sub.findall(NS + "path"):
                f = p.get("fill") or fill
                if not f:
                    continue
                ops, floats = parse_d(p.get("d"), *translate(p))
                layers.append((role, colour(f), 1 if p.get("fill-rule") == "evenodd" else 0, ops, floats))
    with open(dst, "wb") as out:
        out.write(b"SAP1" + struct.pack("<I", len(layers)))
        for role, rgba, evenodd, ops, floats in layers:
            out.write(struct.pack("<BIBII", role, rgba, evenodd, len(ops), len(floats)))
            out.write(bytes(ops))
            out.write(struct.pack("<%df" % len(floats), *floats))
    print(f"{len(layers)} layers, {sum(len(l[4]) for l in layers) // 2} points -> {dst}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
