"""Shared city-print edition, packaging and rendering. No access to user reports."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unicodedata


TOOLS = Path(__file__).resolve().parent
APP = TOOLS.parent / "Written"
STYLE = "origin-v1"
PNG_HEADER = bytes.fromhex("89504e470d0a1a0a0000000d494844520000018000000240080600000084c7b196")


class ArtError(ValueError):
    """Messages are fixed codes. Never include provider output, keys or job data."""


def clean(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
            and all(ch.isprintable() for ch in value))


@dataclass(frozen=True)
class Place:
    city: str
    country: str

    def __post_init__(self):
        if (not clean(self.city, 64) or not self.city[0].isalpha() or
                not all(unicodedata.category(c)[0] in "LM" or c in " .'-’" for c in self.city)
                or not re.fullmatch(r"[A-Z]{2}", self.country)):
            raise ArtError("invalid-place")

    @property
    def key(self):
        return self.country, unicodedata.normalize("NFC", self.city).casefold()


def print_prompt(place, landmark, scene):
    if not clean(landmark, 160) or not clean(scene, 900):
        raise ArtError("invalid-description")
    description = dict(city=place.city, country=place.country, landmark=landmark, scene=scene, label=place.city.upper())
    return (TOOLS / "origin_print.txt").read_text() + json.dumps(description, ensure_ascii=False, separators=(",", ":"))


def checked_png(data):
    if (not 67 <= len(data) <= 1024 * 1024 or not data.startswith(PNG_HEADER)
            or b"IDAT" not in data or not data.endswith(bytes.fromhex("0000000049454e44ae426082"))):
        raise ArtError("invalid-finished-art")
    return data


class Editions:
    """Only packaged artwork is listed here. The manifest never gates discovery."""

    def __init__(self, app=APP):
        self.catalogue = app / "Assets.xcassets"
        self.manifest = app / "Resources/origin-art.json"
        self.rows = json.loads(self.manifest.read_text())
        self.prints = {}
        references = []
        for row in self.rows:
            key = Place(row["city"], row["country"]).key
            if key in self.prints or not re.fullmatch(r"GardenStamp[A-Za-z0-9_]+", row["asset"]):
                raise ArtError("invalid-manifest")
            path = self.catalogue / (row["asset"] + ".imageset") / "stamp.png"
            self.prints[key] = row["landmark"], path
            if row.get("reference") is True:
                references.append(path)
        if len(references) != 1:
            raise ArtError("missing-style-reference")
        self.reference = references[0]
        checked_png(self.reference.read_bytes())

    def lookup(self, place):
        if found := self.prints.get(place.key):
            return found[0], checked_png(found[1].read_bytes())
        return None

    def package(self, place, landmark, png):
        """Bundle a reviewed proof for offline use. Never overwrite existing artwork."""
        if not clean(landmark, 160) or place.key in self.prints:
            raise ArtError("invalid-or-existing-edition")
        checked_png(png)
        folded = unicodedata.normalize("NFKD", place.city).encode("ascii", "ignore").decode().lower()
        slug = re.sub("[^a-z0-9]+", "_", folded).strip("_")
        name = f"GardenStamp_{place.country}_{slug}"
        if not slug or (self.catalogue / (name + ".imageset")).exists():
            name += hashlib.sha256(place.city.encode()).hexdigest()[:12]
        dest = self.catalogue / (name + ".imageset")
        row = dict(city=place.city, country=place.country, asset=name, landmark=landmark)
        with TemporaryDirectory(dir=self.manifest.parent) as work:
            stage = Path(work)
            folder = stage / dest.name
            folder.mkdir()
            (folder / "stamp.png").write_bytes(png)
            (folder / "Contents.json").write_text((self.reference.parent / "Contents.json").read_text())
            updated = stage / self.manifest.name
            updated.write_text("[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False, separators=(",", ":"))
                                                  for r in [*self.rows, row]) + "\n]\n")
            folder.rename(dest)
            try:
                updated.replace(self.manifest)
            except OSError:
                shutil.rmtree(dest)
                raise
        self.rows.append(row)
        self.prints[place.key] = landmark, dest / "stamp.png"
        return dest / "stamp.png"


def finish(source, place, reference, *, reviewed=False):
    """Use the native Mac path or the same portable validation as an AWS worker."""
    backend = os.getenv("WRITTEN_ORIGIN_FINISHER", "swift" if sys.platform == "darwin" else "portable")
    if backend == "portable":
        # Keep Pillow optional for the existing Mac process.
        try:
            import finish_origin_art
        except ImportError:
            raise ArtError("portable-finisher-unavailable") from None
        try:
            return checked_png(finish_origin_art.finish(
                Path(source), place.city.upper(), Path(reference), reviewed=reviewed))
        except finish_origin_art.PrintError as exc:
            raise ArtError(str(exc)) from None
    if backend != "swift" or sys.platform != "darwin":
        raise ArtError("invalid-print-finisher")
    with TemporaryDirectory(prefix="origin-print-") as tmp:
        output = Path(tmp) / "stamp.png"
        args = ["/usr/bin/swift", "-module-cache-path", str(Path(tmp) / "modules"),
                str(TOOLS / "finish_origin_art.swift"), str(source),
                str(output), place.city.upper(), str(reference)]
        # Only the compiler's working environment. No DB or model credentials.
        env = {key: os.environ[key] for key in ("HOME", "TMPDIR", "PATH", "LANG", "DEVELOPER_DIR") if key in os.environ}
        def invoke(cmd):
            return subprocess.run(cmd, capture_output=True, env=env, timeout=50)
        result = invoke(args)
        if reviewed and result.returncode and result.stderr.strip().endswith(b"ocr-unavailable"):
            result = invoke([*args, "--label-reviewed"])
        if result.returncode:
            raise ArtError("print-validation-failed")
        return checked_png(output.read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Add a reviewed full-bleed print to the bundled city editions.")
    parser.add_argument("source", type=Path)
    parser.add_argument("--city", required=True)
    parser.add_argument("--country", required=True)
    parser.add_argument("--landmark", required=True)
    parser.add_argument("--label-reviewed", action="store_true",
                        help="I verified the actual lettering independently if OCR is unavailable.")
    args = parser.parse_args()
    editions = Editions()
    place = Place(args.city, args.country)
    png = finish(args.source, place, editions.reference, reviewed=args.label_reviewed)
    print(editions.package(place, args.landmark, png))
