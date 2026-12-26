"""Manually reviewed standalone terms. Never write here from user feedback."""
from __future__ import annotations

import json
from pathlib import Path
import unicodedata

from . import public_names

REGISTRY = Path(__file__).with_suffix(".json")
SCOPES = ("concept", "musicGenre", "workGenre")


def key(label: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", label).lower().split())


def load_registry(path=REGISTRY):
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != {"revision", "exclusions"} or type(data["revision"]) is not int
            or data["revision"] < 1 or not isinstance(data["exclusions"], list)):
        raise ValueError("Expected a positive revision and a list of exclusions")
    lookup = {}
    for entry in data["exclusions"]:
        if (not isinstance(entry, dict) or set(entry) != {"scope", "label", "aliases", "reason"} or entry["scope"] not in SCOPES
                or entry["reason"] not in ("too_broad", "too_specific", "non_concept")
                or not isinstance(entry["aliases"], list)):
            raise ValueError("Invalid term policy entry")
        for label in [entry["label"], *entry["aliases"]]:
            if (not isinstance(label, str) or not key(label) or len(label) > 100
                    or not label.isprintable() or '$policy$' in key(label)
                    or any(c in key(label) for c in '*%?\\')):
                raise ValueError("Use a short, literal label or alias")
            identity = entry["scope"], key(label)
            if identity in lookup:
                raise ValueError(f"Duplicate scoped label or alias {identity}")
            lookup[identity] = entry["label"]
    return data, lookup


POLICY, EXCLUSIONS = load_registry()


def excluded(scope, label):
    """Only complete subject names and their structured translations qualify."""
    if isinstance(label, dict):
        return any(excluded(scope, label.get(k)) for k in ("english", "original", "term"))
    if not isinstance(label, str) or not label.strip():
        return False
    if (scope, key(label)) in EXCLUSIONS:
        return True
    pair = public_names.pair(label)
    return bool(pair and any((scope, key(s)) in EXCLUSIONS for s in pair.variants()))


def excluded_finding(tag, decision, sources=()):
    """Check the typed subject and its proposed heading. Never scan prose or parents."""
    tag = tag if isinstance(tag, dict) else {}
    if tag.get("type") not in (None, "concept"):
        return False
    form = decision.get("form")
    if form == "genre":
        scopes = ("musicGenre",)
    elif form == "work_genre":
        scopes = ("workGenre",)
    elif tag.get("type") == "concept" or form in ("topic", "specialty"):
        # A reader may call the same music subject a topic. Use typed context
        # or exclusively musical witnesses, without scanning free text.
        music = tag.get("domain") == "Music" or (
            sources and set(sources) <= {"apple_music", "music_library", "spotify"})
        scopes = ("concept", "musicGenre") if music else ("concept",)
    else:
        return False
    names = (tag.get("term"), decision.get("subject"), decision.get("memory_term"))
    return any(excluded(scope, name) for scope in scopes for name in names)


def guidance():
    items = [{k: entry[k] for k in ("scope", "label", "aliases")} for entry in POLICY["exclusions"]]
    return ("Owner-reviewed term exclusions, revision " + str(POLICY["revision"]) +
            ". Use these exact subjects only as context. Do not propose them as independent "
            "findings, including through a translation or a change of type. Keep distinct "
            "subjects and independently supported narrower genres. Never guess a replacement.\n"
            + json.dumps(items, ensure_ascii=False, separators=(",", ":")))
