"""Prepare private, indexed contact sheets of an owner's imported image files for a blind run."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import re
from PIL import Image, ImageDraw, ImageFont, ImageOps


def _font():
    try:
        return ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 17)
    except OSError:
        return ImageFont.load_default()


def _tile(sheet, pen, font, slot, code, row, source, masked=False):
    x, y = slot % 5 * 320, slot // 5 * 324
    with Image.open(source) as img:
        gps = bool(img.getexif().get_ifd(34853))
        if not masked:
            photo = ImageOps.exif_transpose(img).convert("RGB")
            photo.thumbnail((316, 299), Image.Resampling.LANCZOS)
            sheet.paste(photo, (x+(320-photo.width)//2, y+23+(299-photo.height)//2))
    desc = row["kind"] + " " + str(row.get("created", ""))[:10]
    pen.text((x+4,y+1), code + " " + desc, font=font, fill="#16161b")
    return gps


def checked_sheet(path, entries):
    """Rebuild a complete historical packet locally to test for an exact cache hit."""
    sheet = Image.new("RGB", (1600, 1620), "#e9e9e9")
    pen, font = ImageDraw.Draw(sheet), _font()
    for slot, (code,row,source) in enumerate(entries):
        _tile(sheet,pen,font,slot,code,row,source)
    sheet.save(path, quality=93)


def prepare(root, ocr_file):
    os.umask(0o077)
    originals = root / "jpg"
    manifest = json.loads((originals / "manifest.json").read_bytes())["photos"]
    output = root / "vision"
    output.mkdir(mode=0o700, exist_ok=True)
    if (root/"photo-lookup.json").exists():
        raise ValueError("Already sealed")
    images = output / "images"
    images.mkdir(mode=0o700, exist_ok=True)
    # Match local OCR solely by the manifest's opaque filename, without passing
    # the device labels or any previous inference into model packets.
    text = {}
    if ocr_file:
        for block in ocr_file.read_text().split("<article ")[1:]:
            key = re.search(r"<small>#([a-f0-9]{12})</small>", block)
            lines = re.search(r"<pre>(.*?)</pre>", block, re.S)
            if lines and key:
                if key[1] in text:
                    raise ValueError("Ambiguous OCR file key")
                text[key[1]] = unescape(lines[1])
    assert len({p['file'][:12] for p in manifest}) == len(manifest)
    ledger, ids, proof = {}, set(), []
    font = _font()
    for i, row in enumerate(manifest):
        if not re.fullmatch("[a-f0-9]{32}[.]jpg", row["file"]):
            raise ValueError("Invalid photo file")
        source = originals / row["file"]
        assert source.is_file() and not source.is_symlink()
        slot = i % 25
        if slot == 0:
            sheet = Image.new("RGB", (1600, 1620), "#e9e9e9")
            pen = ImageDraw.Draw(sheet)
            notes = []
        code = "P%04d" % (i+1)
        content = text.get(row["file"][:12], "")
        # Do not prime the experiment with a past profile or an evaluation key.
        masked = bool(re.search(r"(?i)(?:written.{0,25}(?:inference|reference|private profile)|"
                                r"private reference|blind (?:comparison|evaluation)|"
                                r"sol[- ]only|profile inference prototype|post.freeze evaluation)", content))
        gps = _tile(sheet,pen,font,slot,code,row,source,masked)
        if not masked:
            alias = images / (code+".jpg")
            if not alias.exists():
                alias.symlink_to(source)
            elif alias.resolve() != source.resolve():
                raise ValueError("Changed manifest")
        else:
            content = ""
        if content:
            notes.append([code, content])
        ledger[code] = dict(row, masked=masked, gps=gps, ocr=bool(content),
                            sheet=1+i//25, digest=sha256(source.read_bytes()).hexdigest())
        if slot == 24 or i + 1 == len(manifest):
            target = output / f"sheet-{1+i//25:02}"
            sheet.save(target.with_suffix(".jpg"), quality=93)
            target.with_suffix(".json").write_text(json.dumps(notes, ensure_ascii=False))
            proof.append(dict(sheet=target.stem, pixels=sha256(target.with_suffix(".jpg").read_bytes()).hexdigest(),
                              ocr=sha256(target.with_suffix(".json").read_bytes()).hexdigest()))
    (root/"photo-lookup.json").write_text(json.dumps(ledger))
    (root/"packet-hashes.json").write_text(json.dumps(proof))
    print("Sheets",len(proof),"records",len(ledger),"masked",sum(p["masked"] for p in ledger.values()),
          "GPS",sum(p["gps"] for p in ledger.values()),"OCR",sum(p["ocr"] for p in ledger.values()))


if __name__ == "__main__":
    import sys
    prepare(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv)>2 else None)

