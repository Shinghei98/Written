"""Run a bounded artwork check without connecting to Supabase or polling either queue."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
from tempfile import mkdtemp
from time import monotonic

from origin_art import Editions, Place
from origin_art_worker import Illustrator
from pet_artist import PetArtist


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="Pay for one synthetic render and its reviews per selected queue.")
    parser.add_argument("--only", choices=("pet", "origin"),
                        help="Exercise one queue with just its own dedicated key.")
    parser.add_argument("--tabby", type=Path,
                        help="Optional synthetic gray tabby reference. Sent for review and editing only with --live.")
    args = parser.parse_args()
    os.umask(0o077)
    queues = [args.only.upper()] if args.only else ["ORIGIN", "PET"]
    if "ORIGIN" in queues:
        place = Place("St. Louis", "US")
        library = Editions()
        if library.lookup(place):
            parser.error("Choose a new uncached city for this smoke test.")
    if args.tabby and "PET" not in queues:
        parser.error("--tabby requires the pet queue.")
    photo = None
    if args.tabby:
        if not args.tabby.is_file() or not 0 < args.tabby.stat().st_size <= 8 * 1024 * 1024:
            parser.error("Provide a synthetic portrait up to 8 MiB.")
        photo = args.tabby.read_bytes()
    # Read only this shell's environment. Never enable a background consumer.
    keys = {q: os.environ.get("WRITTEN_" + q + "_API_KEY", "").strip() for q in queues}
    missing = [q for q in keys if not keys[q]]
    if missing:
        print("Missing " + ", ".join("WRITTEN_" + q + "_API_KEY" for q in missing))
    try:
        socket.getaddrinfo("api.openai.com", 443)
    except OSError:
        raise SystemExit("Provider DNS unavailable. No model requests made.") from None
    if missing:
        raise SystemExit("No model requests made.")
    if not args.live:
        print("Keys present and DNS resolved. No model requests made.")
        return
    parent = Path(__file__).resolve().parents[1] / "outputs"
    parent.mkdir(exist_ok=True)
    dest = Path(mkdtemp(prefix="sticker-live-", dir=parent))
    print("Output folder", dest, flush=True)
    failed = []
    for queue in queues:
        start = monotonic()
        try:
            if queue == "ORIGIN":
                _, png = Illustrator(keys[queue]).render(place, library.reference)
            else:
                png = PetArtist(keys[queue]).render("Cat · Tabby · Gray", photo, lambda: None)
            (dest / (queue.lower() + ".png")).write_bytes(png)
            print(queue, len(png), "bytes", round(monotonic()-start, 1), "seconds", flush=True)
        except Exception as exc:
            failed.append(queue)
            print(queue, "failed", type(exc).__name__, flush=True)
    if failed:
        raise SystemExit("Check failed for " + ", ".join(failed) + ". No automatic retries.")


if __name__ == "__main__":
    main()
