#!/usr/bin/env python3
"""Verify and replay Disney+ or Hulu activity pages from a Written archive."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import uuid

from replay_activity_csv import read_object


ENDPOINTS = {
    "disney_plus": {"/home", "/browse", "/browse/watchlist"},
    "hulu": {"/hub/home", "/my-stuff"},
}


def object_list(value):
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def replay(manifest_path):
    manifest = read_object(manifest_path)
    source = manifest["source"]
    run_id = manifest["capture_run_id"]
    if (
        not isinstance(source, str) or source not in ENDPOINTS
        or not isinstance(run_id, str) or str(uuid.UUID(run_id)).upper() != run_id
    ):
        raise ValueError("Invalid archive source or run ID")
    prefix = f"{source}__{run_id}__"
    schema = f"written-{source.replace('_', '-')}-capture-v1"
    if manifest["schema"] != schema or manifest_path.name != f"{prefix}manifest.json.gz":
        raise ValueError("Manifest schema or filename does not match its source and run ID")

    received = manifest["responses_received"]
    archived = manifest["responses_archived"]
    status = manifest["capture_status"]
    pages = manifest["pages"]
    shortfalls = manifest["shortfalls"]
    if (
        type(received) is not int or type(archived) is not int
        or not 0 <= archived <= received
        or not object_list(pages) or len(pages) != archived
        or not object_list(shortfalls)
        or status not in ("complete", "partial")
        or (status == "complete" and (received != archived or shortfalls))
    ):
        raise ValueError("Invalid manifest counts or capture status")

    coverage = []
    viewing_items = []
    watchlist_items = []
    previous = 0
    for entry in pages:
        filename = entry["object"]
        match = re.fullmatch(rf"{re.escape(prefix)}page-([1-9][0-9]*)\.json\.gz", filename)
        if match is None:
            raise ValueError("Unexpected page filename")
        number = int(match[1])
        if not previous < number <= received:
            raise ValueError(f"Page {number} is out of order or outside the captured range")
        previous = number
        endpoint = entry["endpoint"]
        hulu_collection = source == "hulu" and re.fullmatch(r"/hub/home/collection/[A-Za-z0-9_-]+", endpoint)
        if endpoint not in ENDPOINTS[source] and not hulu_collection:
            raise ValueError(f"Unexpected endpoint on page {number}")

        page = read_object(manifest_path.with_name(filename))
        if (
            page["schema"] != "written-raw-capture-v1" or page["kind"] != "web_activity_markup"
            or page["source"] != source or page["capture_run_id"] != run_id
            or type(page["page_number"]) is not int or page["page_number"] != number
            or page["endpoint"] != endpoint
        ):
            raise ValueError(f"Unexpected archive metadata on page {number}")
        text = page["body_utf8"]
        if not isinstance(text, str):
            raise ValueError(f"Invalid activity payload on page {number}")
        body = text.encode("utf-8")
        if (
            len(body) != entry["body_bytes"] or len(body) != page["body_bytes"]
            or hashlib.sha256(body).hexdigest() != entry["body_sha256"]
            or page["body_sha256"] != entry["body_sha256"]
        ):
            raise ValueError(f"Checksum or length mismatch on page {number}")

        activity = json.loads(text)
        if (
            not isinstance(activity, dict) or activity.get("path") != endpoint
            or type(activity.get("covered")) is not bool
            or not isinstance(activity.get("sections"), list)
            or not all(isinstance(section, str) for section in activity["sections"])
            or not object_list(activity.get("items"))
            or not object_list(activity.get("watchlist"))
        ):
            raise ValueError(f"Invalid activity data on page {number}")
        coverage.append({
            "page_number": number,
            "endpoint": endpoint,
            "collection_detected": activity["covered"],
            "sections": activity["sections"],
            "viewing_items": len(activity["items"]),
            "watchlist_items": len(activity["watchlist"]),
        })
        viewing_items.extend(activity["items"])
        watchlist_items.extend(activity["watchlist"])

    return {
        "source": source,
        "capture_run_id": run_id,
        "archive_status": status,
        "responses_received": received,
        "responses_archived": archived,
        "coverage": {
            "scope": "visible_activity_collections",
            "full_history": "unverified",
            "pages": coverage,
            "shortfalls": shortfalls,
        },
        "viewing_items": viewing_items,
        "watchlist_items": watchlist_items,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Manifest downloaded beside the pages of this run")
    args = parser.parse_args()
    try:
        print(json.dumps(replay(args.manifest), ensure_ascii=False, indent=2))
    except (OSError, EOFError, TypeError, ValueError, KeyError) as error:
        parser.exit(1, f"Archive replay failed: {error}\n")


if __name__ == "__main__":
    main()
