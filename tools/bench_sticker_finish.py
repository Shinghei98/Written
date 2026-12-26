"""Compare local CPU finishing on a Mac or Linux, without a provider, credentials or user files."""
import argparse
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageDraw

import finish_origin_art as city
from origin_art import Editions, Place
from pet_artist import _finish


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 100:
        parser.error("Choose 1 through 100 rounds")
    timings = {"city": [], "pet": []}
    library = Editions()
    # Reuse a synthetic alpha mask. This measures raster operations only.
    photo = Image.new("RGBA", (1024, 1024))
    ImageDraw.Draw(photo).ellipse((96, 120, 900, 840), fill="brown")
    stream = BytesIO()
    photo.save(stream, "PNG")
    painting = stream.getvalue()

    with TemporaryDirectory() as scratch, patch.object(city.shutil, "which", return_value=None):
        source = Path(scratch) / "fixture.png"
        for item in library.rows:
            place = Place(item["city"], item["country"])
            _, bundled = library.lookup(place)
            with Image.open(BytesIO(bundled)) as stamp:
                panel = stamp.crop(city.PRINT)
                panel.resize((1024, 1536), Image.Resampling.LANCZOS).save(source)
            for _ in range(args.rounds):
                start = perf_counter()
                city.finish(source, place.city.upper(), library.reference, reviewed=True)
                timings["city"].append(perf_counter() - start)
                start = perf_counter()
                _finish(painting)
                timings["pet"].append(perf_counter() - start)
    print("Portable finishing only. Excludes model calls, OCR, database and network time.")
    for key, values in timings.items():
        print(f"{key} n={len(values)} median={median(values):.3f}s max={max(values):.3f}s")


if __name__ == "__main__":
    main()
