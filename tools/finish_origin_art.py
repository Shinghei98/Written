"""Portable Origin print finisher for the worker. Only public artwork enters this module."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import unicodedata

from PIL import Image, ImageCms, ImageOps


# Match finish_origin_art.swift. Coordinates refer to the upper-left of the bitmap.
SIZE = (384, 576)
PRINT = (21, 23, 363, 553)
PAPER = (7, 8, 377, 568)
MAX_BYTES = 32 * 1024 * 1024
TSV_HEADER = "level page_num block_num par_num line_num word_num left top width height conf text".split()


class PrintError(ValueError):
    """Fixed codes only. Never expose an OCR transcript or an image path."""


def _decode(path: Path) -> Image.Image:
    try:
        with path.open("rb") as file:
            data = file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or not data.endswith(bytes.fromhex("0000000049454e44ae426082")):
            raise PrintError("invalid-png")
        with Image.open(BytesIO(data), formats=["PNG"]) as png:
            if (not 342 <= png.width <= 4096 or not 530 <= png.height <= 4096
                    or png.n_frames != 1 or "loop" in png.info):
                raise PrintError("invalid-png")
            png.verify()  # Check chunk CRCs before decoding any pixels.
        with Image.open(BytesIO(data), formats=["PNG"]) as png:
            png.load()
            if png.getexif().get(274, 1) != 1:
                raise PrintError("invalid-png")
            image = png.convert("RGBA")
            if profile := png.info.get("icc_profile"):
                ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(BytesIO(profile)),
                                          ImageCms.createProfile("sRGB"), inPlace=True)
            image.info.clear()  # No original text, EXIF or other metadata in an edition.
            return image
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, ImageCms.PyCMSError):
        raise PrintError("invalid-png") from None


def _inks(image: Image.Image) -> tuple[int, int, int, int, int]:
    """Use the same ink thresholds and letter stroke test as the Swift finisher."""
    w, h = image.size
    pixels = image.load()
    sky = foreground = vermilion = lettering = stroke = tallest = 0
    left = right = top = bottom = 0
    for y in range(h):
        letters = 0
        for x in range(w):
            r, g, b, alpha = pixels[x, y]
            if alpha < 250:
                raise PrintError("transparent-print")
            if r > 220 and g > 205 and b > 175:
                left += x < 2
                right += x >= w - 2
                top += y < 2
                bottom += y >= h - 2
            if y < h // 3 and r > 175 and r > g + 20 and r > b + 60:
                sky += 1
            if r > 173 and r > g + 92 and r > b + 102 and g < 133:
                vermilion += 1
            if y > 2 * h // 3:
                if r < 95 and g < 171 and b < 170 and g > r + 13 and b > r + 10:
                    foreground += 1
                if x < 3 * w // 4 and r > 192 and g > 170 and b > 118:
                    letters += 1
        lettering += letters
        stroke = stroke + 1 if letters >= 6 else 0
        tallest = max(tallest, stroke)
    if max(left, right) > h * 18 // 10 or max(top, bottom) > w * 18 // 10:
        raise PrintError("border-in-print")
    return sky, foreground, vermilion, lettering, tallest


def _spelling(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if c.isalnum())


def _verify_label(image: Image.Image, title: str, reviewed: bool) -> None:
    # The worker already makes a separate, blind visual review. Only a genuinely
    # unavailable engine permits that review to stand alone, never a bad read.
    engine = shutil.which("tesseract")
    if not engine:
        if reviewed:
            return
        raise PrintError("ocr-unavailable")

    # Dark type on light paper, without any hint of the requested city to OCR.
    w, h = image.size
    start = int(h * .58)
    region = image.crop((0, start, w, h)).convert("L")
    image_data = BytesIO()
    ImageOps.invert(region).save(image_data, "PNG")
    try:
        result = subprocess.run(
            [engine, "stdin", "stdout", "--psm", "11", "-c", "load_system_dawg=0",
             "-c", "load_freq_dawg=0", "tsv"], input=image_data.getvalue(),
            env={"OMP_THREAD_LIMIT": "1"}, capture_output=True, timeout=20, check=True)
        lines = result.stdout.decode("utf-8").splitlines()
        if not lines or lines[0].split() != TSV_HEADER:
            raise ValueError
        words = []
        for line in lines[1:]:
            fields = line.split("\t", 11)
            if len(fields) != 12:
                raise ValueError
            if fields[0] != "5":  # TSV words in reading order
                continue
            x, y, width, height = map(int, fields[6:10])
            if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > w or y + height > h - start:
                raise ValueError
            if height >= .022 * h and _spelling(fields[11]):
                words.append((x, fields[11]))
    except (OSError, ValueError, subprocess.SubprocessError):
        raise PrintError("ocr-failed") from None
    if not words or min(x for x, _ in words) >= .24 * w:
        raise PrintError("label-missing")
    if _spelling("".join(word for _, word in words)) != _spelling(title):
        raise PrintError("label-mismatch")


def finish(source: Path, title: str, reference: Path, *, reviewed: bool) -> bytes:
    if not _spelling(title) or len(title) > 128:
        raise PrintError("invalid-city")
    stamp = _decode(reference)
    if stamp.size != SIZE or stamp.getbbox() != PAPER:
        raise PrintError("invalid-reference")
    sample = stamp.crop(PRINT)
    full = _decode(source)
    if not .59 <= full.width / full.height <= .73:
        raise PrintError("wrong-proportions")
    print_image = full.resize(sample.size, Image.Resampling.LANCZOS)
    sky, foreground, red, lettering, tallest = _inks(print_image)
    ref_sky, ref_foreground, ref_red, ref_lettering, _ = _inks(sample)
    if (min(ref_sky, ref_foreground, ref_red, ref_lettering) <= 0 or sky * 4 < ref_sky
            or foreground * 4 < ref_foreground or red * 6 < ref_red):
        raise PrintError("palette-mismatch")
    if tallest < 12 or lettering * 10 < ref_lettering:
        raise PrintError("label-missing")
    _verify_label(full, title, reviewed)

    # Every bundled edition has the identical antialiased paper and perforations.
    # Replace the entire interior to preserve that exact edge on either platform.
    # Composite nearly opaque edge pixels against paper, never the old scene.
    stamp.paste((252, 240, 212, 255), PRINT)
    stamp.alpha_composite(print_image, dest=PRINT[:2])
    output = BytesIO()
    stamp.save(output, "PNG")
    return output.getvalue()
