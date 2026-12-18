"""Read-only links to existing concepts, with local provisional terms for new subjects."""

import csv
from collections import defaultdict
from pathlib import Path

from ..graph import OntologyGraph
from ..normalize import normalize_text
from .intake import digest


def catalog(directory: Path):
    core = OntologyGraph.from_seed_dir(directory)
    terms = {
        key: c.label
        for key, c in core.concepts.items()
        if c.status == "active"
        and c.sensitivity == "ordinary"
        and c.inference_policy.value != "prohibited"
    }
    aliases = defaultdict(set)
    edges = set()

    def rows(suffix):
        for path in sorted(directory.glob("*_" + suffix + ".csv")):
            with path.open(encoding="utf-8-sig", newline="") as stream:
                yield from csv.DictReader(stream)

    for row in rows("concepts"):
        if (
            row["status"] == "active"
            and row["sensitivity"] == "ordinary"
            and row["inference_policy"] not in ("blocked", "prohibited")
        ):
            terms[row["concept_key"]] = row["preferred_label"]
    for key, label in terms.items():
        aliases[normalize_text(label)].add(key)
    for row in rows("aliases"):
        if row["concept_key"] in terms and row["alias_type"] in (
            "preferred",
            "alternate",
        ):
            aliases[normalize_text(row["alias"])].add(row["concept_key"])
    for row in rows("relations"):
        if (
            row["status"] == "active"
            and row["subject_key"] in terms
            and row["object_key"] in terms
        ):
            edges.add((row["subject_key"], row["predicate_key"], row["object_key"]))
    return (
        terms,
        {
            alias: next(iter(keys))
            for alias, keys in aliases.items()
            if alias and len(keys) == 1
        },
        sorted(edges),
    )


def index_terms(db, directory, participant, claims):
    """Search aids only. A phrase match never creates an interest or alters a score."""
    terms, aliases, edges = catalog(directory)
    db.executemany("INSERT INTO concept VALUES(?,?,'shared')", terms.items())
    db.executemany("INSERT INTO relation VALUES(?,?,?)", edges)
    db.executemany("INSERT INTO alias VALUES(?,?)", aliases.items())
    for row in claims:
        label = row["label"]
        norm = normalize_text(label)
        key = aliases.get(norm)
        if not key:
            key = "private:" + digest([participant, norm or label])[:24]
            db.execute(
                "INSERT OR IGNORE INTO concept VALUES(?,?,'provisional')", (key, label)
            )
        db.execute(
            "INSERT INTO claim_topic VALUES(?,?,?)",
            (row["id"], key, "alias" if key in terms else "provisional"),
        )
        # A whole phrase in a compound label can be useful for lookup even
        # when the two concepts aren't equivalent. Omit short ambiguous names.
        for alias, target in aliases.items():
            if target != key and len(alias) >= 4 and f" {alias} " in f" {norm} ":
                db.execute(
                    "INSERT OR IGNORE INTO claim_topic VALUES(?,?,'mention')",
                    (row["id"], target),
                )
    return digest([terms, aliases, edges])
