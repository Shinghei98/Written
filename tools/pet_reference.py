"""Select one saved pet, keeping each portrait bound to its original profile.

Only the caller can authorize a source, snapshot and storage folder. This module
accepts bare object names within that folder. Never list objects, open retailer
URLs, write private data to disk, or pass purchase rows to the artist.
"""
from __future__ import annotations

import base64
from collections import Counter
from collections.abc import Callable
import csv
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
import re
import unicodedata
import zlib

_MIB = 1024 * 1024
_MAX_PHOTO = 8 * _MIB
_MAX_CSV = 16 * _MIB
_HEADER = ("record_type,order_id,product_id,product_title,order_date,quantity,pet_id,pet_name,"
           "species,breed,birthday,age,sex,weight,weight_unit,gotcha_day,color,mixed_breed,"
           "spayed_or_neutered").split(",")


def _check(condition):
    if not condition:
        raise ValueError("pet-archive-invalid")


def _unpack(raw):
    # RawArchive.stageActivityCSV writes one gzip member per page. Cap both
    # sides of decompression before parsing its embedded base64/JSON.
    _check(isinstance(raw, bytes) and 0 < len(raw) <= 2 * _MIB)
    try:
        decoder = zlib.decompressobj(31)
        data = decoder.decompress(raw, 2 * _MIB + 1)
        _check(decoder.eof and not decoder.unused_data and len(data) <= 2 * _MIB)
        result = json.loads(data.decode("utf-8"))
    except (zlib.error, RecursionError, ValueError):
        raise ValueError("pet-archive-invalid") from None
    _check(isinstance(result, dict))
    return result


def _bounded(n, limit):
    return type(n) is int and 0 < n <= limit


def _parts(read, source, run, meta, kind, start, count, limit):
    size = meta.get("bytes")
    _check(_bounded(count, limit // _MIB) and _bounded(size, limit))
    data = bytearray()
    for number in range(start, start + count):
        page = _unpack(read(f"{source}__{run}__page-{number}.json.gz"))
        _check(page.get("kind") == kind and page.get("source") == source
               and page.get("capture_run_id") == run
               and type(page.get("page_number")) is int and page["page_number"] == number
               and type(page.get("offset")) is int and page["offset"] == len(data)
               and _bounded(page.get("body_bytes"), _MIB)
               and isinstance(page.get("body_base64"), str))
        try:
            part = base64.b64decode(page["body_base64"], validate=True)
        except ValueError:
            raise ValueError("pet-archive-invalid") from None
        _check(len(part) == page["body_bytes"] and len(data) + len(part) <= size
               and page.get("body_sha256") == sha256(part).hexdigest())
        data.extend(part)
    _check(len(data) == size and meta.get("sha256") == sha256(data).hexdigest())
    return bytes(data)


def _saved_pets(body):
    # Keep only the pet fields needed to validate the two iOS projections.
    # Chewy and PetSmart originally exported 15 and 16 columns respectively.
    pets = {}
    try:
        rows = csv.reader(TextIOWrapper(BytesIO(body), encoding="utf-8", newline=""), strict=True)
        header = next(rows, None)
        _check(header in (_HEADER, _HEADER[:15], _HEADER[:16]))
        for row in rows:
            _check(len(row) == len(header) and row[0] in ("purchase", "pet_profile"))
            if row[0] == "purchase":
                continue
            pet_id, name, species, breed = row[6:10]
            _check(name.strip() and len(pets) < 256)
            # AmazonOrderSnapshot.Purchase.id (including the no-retailer-ID case).
            key = ("pet", pet_id) if pet_id else ("pet", "", name.lower(), species.lower())
            _check(key not in pets)
            detail = " · ".join(filter(None, (species, breed)))
            # ExtraFields.make replaces its separators before syncing the color.
            color = row[16].replace(";", " ").replace("=", " ") if len(row) > 16 else ""
            pets[key] = (name, species, detail, color)
    except (csv.Error, UnicodeError):
        raise ValueError("pet-archive-invalid") from None
    return pets


def _capture(source, manifest, read):
    src = source + "_orders"
    parts = manifest.split("__")
    _check(len(parts) == 3 and parts[0] == src and parts[2] == "manifest.json.gz")
    run = parts[1]
    _check(re.fullmatch(r"[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}", run))
    meta = _unpack(read(manifest))
    _check(meta.get("schema") == "written-activity-csv-v1" and meta.get("capture_status") == "complete"
           and meta.get("source") == src and meta.get("capture_run_id") == run
           and meta.get("provenance") == f"written_csv_from_{source}_account_pages")
    # AmazonOrderSnapshot.Coverage.rawValue, not the Swift case name.
    if meta.get("history_coverage") != "account_history":
        return {}, {}
    count = meta.get("page_count")
    original = meta.get("original_file")
    _check(isinstance(original, dict) and original.get("content_type") == "text/csv")
    pets = _saved_pets(_parts(read, src, run, original, "activity_csv_part", 1, count, _MAX_CSV))
    portraits = {}
    entries = meta.get("pet_portraits", [])
    _check(isinstance(entries, list) and len(entries) <= len(pets))
    failures = meta.get("pet_portrait_failures", 0)
    _check(type(failures) is int and 0 <= failures <= len(pets) - len(entries))
    first = count + 1
    for entry in entries:
        _check(isinstance(entry, dict) and isinstance(entry.get("pet_record_id"), list)
               and all(isinstance(part, str) for part in entry["pet_record_id"]))
        key = tuple(entry["pet_record_id"])
        _check(key in pets and key not in portraits and entry.get("pet_name") == pets[key][0]
               and type(entry.get("first_page")) is int and entry["first_page"] == first
               and _bounded(entry.get("page_count"), _MAX_PHOTO // _MIB)
               and _bounded(entry.get("bytes"), _MAX_PHOTO)
               and isinstance(entry.get("sha256"), str)
               and re.fullmatch(r"[a-f0-9]{64}", entry["sha256"])
               and entry.get("content_type") in ("image/jpeg", "image/png", "image/webp"))
        portraits[key] = entry
        first += entry["page_count"]
    # RawArchive counts failed downloads without recording which pets failed.
    # Until a fresh store import, only successfully attached portraits are safe
    # in this capture. A missing entry no longer proves the pet had no photo.
    if failures:
        pets = {key: pets[key] for key in portraits}
    # The same image assigned to multiple pets is ambiguous. Do not paint it
    # or silently replace either pet's linked portrait with a description.
    uses = Counter(entry["sha256"] for entry in entries)
    for key, entry in portraits.items():
        if uses[entry["sha256"]] > 1:
            pets.pop(key)
    return pets, portraits


def _appearance(name, species, detail, color):
    name = unicodedata.normalize("NFKC", name).strip().casefold()

    def label(text):
        value = unicodedata.normalize("NFKC", text).strip()
        if (not value or len(value) > 80 or not any(ch.isalpha() for ch in value)
                or value.casefold() in {"unknown", "other", "n/a", "none", "not provided", "not set", "not added yet"}
                or not all(unicodedata.category(c)[0] in "LM" or c in " &,'’-/()" for c in value)
                or re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", value.casefold())):
            return ""
        return value

    # Only include the appearance projection, never raw extra fields or pet IDs.
    breed = detail.removeprefix(species + " · ") if species else detail
    if species and not detail.startswith(species + " · "):
        breed = ""
    species, breed, color = label(species), label(breed), label(color)
    facts = [f for f in (species, breed, color) if f]
    while facts and len(" · ".join(facts)) > 160:
        facts.pop()
    specific = bool(breed and breed in facts and breed != species or species and color and color in facts)
    return " · ".join(facts), specific


def select_reference(profiles: list[dict], read: Callable[[str], bytes]) -> tuple[str, bytes | None] | None:
    """Use the first portrait in caller priority order, else the first usable description.

    Supply current, permitted pet rows only and one current archive per source.
    A missing manifest denotes a description-only source. A missing storage
    object must raise from read() so that a partial download cannot downgrade a
    portrait. The artist owns image decoding, metadata removal and visual review.
    """
    fallback = None
    captures = {}
    for row in profiles:
        source = row.get("source")
        if source not in ("chewy", "petsmart") or row.get("data_type", "pet") != "pet":
            continue
        fields = tuple(row.get(k) or "" for k in ("name", "creator", "detail", "color"))
        item = row.get("item_id")
        if not (all(isinstance(v, str) and len(v) <= 256 for v in fields)
                and fields[0].strip() and isinstance(item, str) and item.strip()):
            continue
        name, species, _, _ = fields
        description, specific = _appearance(*fields)
        manifest = row.get("manifest")
        if manifest is not None:
            _check(isinstance(manifest, str))
            if source not in captures:
                captures[source] = (manifest, *_capture(source, manifest, read))
            current, pets, portraits = captures[source]
            _check(manifest == current)
            key = ("pet", "", name.lower(), species.lower()) if item == f"{name}|{species}" else ("pet", item)
            if pets.get(key) != fields:
                continue
            if entry := portraits.get(key):
                data = _parts(read, source + "_orders", manifest.split("__")[1], entry,
                              "pet_portrait_part", entry["first_page"], entry["page_count"], _MAX_PHOTO)
                return description, data
        if specific and fallback is None:
            fallback = (description, None)
    return fallback
