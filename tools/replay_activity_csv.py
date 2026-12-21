#!/usr/bin/env python3
"""Reconstruct an activity CSV and optional pet portraits from downloaded Written archives."""

import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid


SOURCES = {"netflix_export", "playstation_export", "xbox_export", "amazon_orders", "chewy_orders", "petsmart_orders"}


def read_object(path):
    with gzip.open(path, "rt", encoding="utf-8") as archived:
        value = json.load(archived)
    if not isinstance(value, dict):
        raise ValueError(f"Invalid archive object {path.name}")
    return value


def replay(manifest_path, output_path, portraits_dir=None):
    manifest = read_object(manifest_path)
    source = manifest["source"]
    run_id = manifest["capture_run_id"]
    if manifest["schema"] != "written-activity-csv-v1" or manifest["capture_status"] != "complete":
        raise ValueError("Expected a complete activity CSV manifest")
    if source not in SOURCES or str(uuid.UUID(run_id)).upper() != run_id:
        raise ValueError("Invalid archive source or run ID")
    prefix = f"{source}__{run_id}__"
    if manifest_path.name != f"{prefix}manifest.json.gz":
        raise ValueError("Manifest filename does not match its source and run ID")

    original = manifest["original_file"]
    page_count = manifest["page_count"]
    if original["content_type"] != "text/csv":
        raise ValueError("Invalid CSV manifest metadata")

    replay_file(manifest_path, manifest, original, "activity_csv_part", 1, page_count, output_path)
    if portraits_dir is None:
        return
    portraits_dir.mkdir(parents=True, exist_ok=True)
    next_page = page_count + 1
    extensions = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}
    for index, portrait in enumerate(manifest.get("pet_portraits", []), 1):
        if portrait["first_page"] != next_page or not portrait["content_type"].startswith("image/"):
            raise ValueError(f"Unexpected metadata for portrait {index}")
        extension = extensions.get(portrait["content_type"], ".image")
        replay_file(
            manifest_path, manifest, portrait, "pet_portrait_part",
            next_page, portrait["page_count"], portraits_dir / f"portrait-{index}{extension}",
        )
        next_page += portrait["page_count"]


def replay_file(manifest_path, manifest, original, kind, first_page, page_count, output_path):
    if type(page_count) is not int or page_count < 1:
        raise ValueError(f"Invalid part count for {output_path.name}")
    source = manifest["source"]
    run_id = manifest["capture_run_id"]
    prefix = f"{source}__{run_id}__"
    digest = hashlib.sha256()
    offset = 0
    descriptor, temporary_path = tempfile.mkstemp(prefix=".written-replay-", dir=output_path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            for number in range(first_page, first_page + page_count):
                page = read_object(manifest_path.with_name(f"{prefix}page-{number}.json.gz"))
                if (
                    page["kind"] != kind
                    or page["source"] != source
                    or page["capture_run_id"] != run_id
                    or page["page_number"] != number
                    or page["offset"] != offset
                ):
                    raise ValueError(f"Unexpected metadata for part {number}")
                part = base64.b64decode(page["body_base64"], validate=True)
                if not part or len(part) != page["body_bytes"] or hashlib.sha256(part).hexdigest() != page["body_sha256"]:
                    raise ValueError(f"Checksum or length mismatch for part {number}")
                output.write(part)
                digest.update(part)
                offset += len(part)

        if offset != original["bytes"] or digest.hexdigest() != original["sha256"]:
            raise ValueError(f"Reconstructed file does not match the original {output_path.name}")
        os.link(temporary_path, output_path)
    finally:
        os.unlink(temporary_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Manifest downloaded beside all parts of this run")
    parser.add_argument("output", type=Path, help="Path of the new CSV")
    parser.add_argument("--portraits-dir", type=Path, help="Directory for the recovered pet portraits")
    args = parser.parse_args()
    try:
        replay(args.manifest, args.output, args.portraits_dir)
    except (OSError, EOFError, TypeError, ValueError, KeyError) as error:
        parser.exit(1, f"Archive replay failed: {error}\n")


if __name__ == "__main__":
    main()
