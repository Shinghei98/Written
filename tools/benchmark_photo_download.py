"""Measure a private, download-only replay in an empty cache. No OCR, models or writes to Supabase."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import time

from personality_worker import Project, Live, check, _failure
from prepare_internal_recall import _bytes, _owner
import source_files


def benchmark(private_folder, *, expected_count=None, receipt=None):
    started = time.monotonic()
    project = Project(private_folder)
    timings = {}
    with ExitStack() as stack:
        stack.callback(project.verifier.close)
        stack.callback(project.storage.close_thread)
        tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=project.root))
        # No latest.json or previous image, control or inference cache available.
        project.root = Path(tmp)
        project.cache_root = project.root / "empty"
        project.cache_root.mkdir(mode=0o700)
        check(not any(project.cache_root.iterdir()), "Cache must be empty")
        initialized = time.monotonic()
        revision, images, checksums = source_files.photo_inventory(project, Live, timings=timings)
        check(bool(images) and (expected_count is None or len(images) == expected_count),
              "Unexpected image count")

        discovered = time.monotonic()
        cold_rows = project.verifier.rows
        def recheck():
            current, _, _ = source_files.photo_inventory(project, Live)
            check(current == revision, "Photo inventory changed")

        recheck()
        prepared = time.monotonic()
        print("Cold transfer starting", len(images), "photos", source_files.PHOTO_WORKERS, "workers",
              "setup seconds", round(prepared-started, 3), flush=True)
        try:
            files = source_files.fetch_photos(project, images, checksums=checksums, recheck=recheck, timings=timings)
        finally:
            print("Request totals", json.dumps(dict(project.storage.stats), sort_keys=True), flush=True)
        transferred = time.monotonic()
        check(files.keys() == images.keys() and project.storage.stats["photo_ok"] == len(images),
              "Incomplete cold transfer")
        expected = checksums
        if receipt:
            previous = json.loads(_bytes(receipt))
            _owner(previous, project.owner)
            expected = previous["files"]
            check(images.keys() <= expected.keys() and all(expected[name] for name in images),
                  "Prior receipt is missing photos")
        # One independent read per photo checks its signed cache entry and,
        # when supplied, its hash from the previous receipt.
        verified = dict(source_files.reusable_photos(project, images, checksums=expected))
        check(verified == files, "Checkpoint or previous receipt verification failed")
        finished = time.monotonic()
        timings.update(local_init_s=initialized-started, discovery_s=discovered-initialized,
                       preflight_s=prepared-discovered, setup_s=prepared-started,
                       photo_phase_s=transferred-prepared, audit_s=finished-transferred,
                       checkpoint_s=transferred-prepared-timings["transfer_s"]-timings["final_recheck_s"],
                       db_connect_s=project.verifier.connect_s, db_queries_s=project.verifier.query_s,
                       total_s=finished-started)
        return dict(photos=len(files), bytes=sum(v[1] for v in images.values()), workers=source_files.PHOTO_WORKERS,
                    stats=dict(project.storage.stats), initial_cache_hits=0, checkpoints=len(verified),
                    matched_prior_hashes=len(verified) if receipt else None,
                    db_connections=project.verifier.connections, snapshots=project.verifier.rounds,
                    setup_inventory_rows=cold_rows, later_inventory_rows=project.verifier.rows-cold_rows,
                    **{k: round(v,3) for k,v in timings.items()})


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_folder", type=Path)
    parser.add_argument("--expected-count", type=int)
    parser.add_argument("--receipt", type=Path, help="Optional previous receipt for after-the-fact hash comparison")
    args = parser.parse_args()
    try:
        print(json.dumps(benchmark(args.private_folder, expected_count=args.expected_count, receipt=args.receipt)))
    except Exception as exc:
        _failure(exc)
        raise SystemExit(1)
