"""Run with PYTHONPATH=semantic/src python3.12 -m written_ontology.model_v0 --help."""

import argparse
import json
import os
import sqlite3
from pathlib import Path

from ..normalize import normalize_text
from .benchmark import grade_history, overview, save_report
from .intake import freeze, read
from .release import VERSION, WEIGHTS, WEIGHTS_FILE, WEIGHTS_SHA256
from .store import (
    ONTOLOGY,
    connect,
    import_reference,
    import_review,
    prepare,
    publish,
    write_context,
)


def refresh(folder):
    marker = folder / ".written-overview"
    if (folder / "index.html").exists() and not marker.exists():
        raise FileExistsError(
            "Choose a dedicated overview folder without an existing index"
        )
    cases = []
    for dbpath in sorted(folder.glob("*/case.sqlite3")):
        with connect(dbpath.parent) as db:
            cases.append((dbpath.parent, save_report(db, dbpath.parent)))
    if not cases or any(
        len({m[k] for _, m in cases}) != len(cases)
        for k in ("input_sha256", "participant_id")
    ):
        raise ValueError("Use one distinct snapshot per participant for this overview")
    publish(marker, "written-overview-v1")
    overview(folder, cases)


def find(db, text):
    query = normalize_text(text)
    if not query:
        raise ValueError("Enter a term or a claim ID")
    # Bind aliases and exact IDs independently. User rewrites should remain
    # searchable without inheriting an old mapping as proof.
    related = {
        v
        for (v,) in db.execute(
            """SELECT DISTINCT t.claim_id FROM claim_topic t JOIN alias a
                                         ON t.concept_id=a.concept_id WHERE a.text=?""",
            (query,),
        )
    }
    output = []
    for (
        key,
        label,
        kind,
        origin,
        truth,
        pick,
        raw,
    ) in db.execute("""SELECT d.claim_id,d.label,d.kind,d.origin,
        d.truth,d.priority,c.scored FROM private_draft d LEFT JOIN candidate c ON c.id=d.claim_id
        ORDER BY d.priority DESC, c.rank IS NULL, c.rank"""):
        if (
            text != key
            and query not in normalize_text(label)
            and not (origin == "model" and key in related)
        ):
            continue
        item = {
            "id": key,
            "label": label,
            "kind": kind,
            "truth": truth,
            "origin": origin,
            "priority": bool(pick),
        }
        if origin == "model":
            row = json.loads(raw)
            item.update(
                rank=row["rank"],
                support=row["support_score"],
                importance=row["importance_score"],
                evidence_ids=row["ids"],
            )
            if key == text:
                item.update(
                    features=row["features"],
                    sources=row["contributions"],
                    reason=row["reason"],
                )
        output.append(item)
    return output


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        description="Written v0 · private, offline inference review"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def operation(name, help_text, *paths):
        p = sub.add_parser(name, help=help_text)
        for path in paths:
            p.add_argument(path, type=Path)
        return p

    operation("version", "Show the verified model and ranking weights")
    operation(
        "freeze",
        "Verify new reader responses against assigned evidence",
        "feed",
        "destination",
    )
    p = operation("prepare", "Score once in a fresh private folder", "source", "case")
    p.add_argument("--participant", required=True)
    p.add_argument("--ontology", type=Path, default=ONTOLOGY)
    p = operation(
        "context", "Create a separate, empty self-description form", "destination"
    )
    p.add_argument("--participant", required=True)
    operation(
        "import",
        "Apply an exported review or store a separate self-description",
        "case",
        "response",
    )
    operation(
        "grades",
        "Attach historical grades after scoring",
        "case",
        "comparison",
        "reference",
    )
    operation(
        "report", "Regenerate one case's current private draft and metrics", "case"
    )
    operation(
        "overview",
        "Build an operator index of the cases directly inside one folder",
        "folder",
    )
    p = operation(
        "find", "Find a private term or inspect its original claim ID", "case"
    )
    p.add_argument("term")
    args = parser.parse_args(argv)
    action = args.command
    try:
        if action == "version":
            print(
                json.dumps(
                    {
                        "model_version": VERSION,
                        "weights": WEIGHTS_FILE.name,
                        "weights_sha256": WEIGHTS_SHA256,
                        "origin": WEIGHTS["origin"],
                    },
                    indent=2,
                )
            )
            return
        if action == "freeze":
            freeze(args.feed, args.destination)
            return
        if action == "context":
            if args.destination.exists():
                raise FileExistsError("Choose a new form filename")
            write_context(args.destination, args.participant)
            return
        if action == "overview":
            refresh(args.folder)
            print("Private overview:", args.folder / "index.html")
            return
        if action == "prepare":
            prepare(args.source, args.case, args.participant, ontology=args.ontology)
        with connect(args.case) as db:
            if action == "find":
                print(json.dumps(find(db, args.term), ensure_ascii=False, indent=2))
                return
            if action == "import":
                payload = read(args.response)
                if payload["schema"] == "written-reference-v1":
                    import_reference(db, payload)
                else:
                    added = import_review(db, payload)
                    print(f"New feedback events: {added}")
            if action == "grades":
                grade_history(db, args.comparison, args.reference)
            db.commit()
            m = save_report(db, args.case)
            print(
                m["participant_id"],
                m["model_version"],
                m["all"],
                "packet",
                m["packet_id"][:12],
            )
        if (
            action in ("grades", "import")
            and (args.case.parent / ".written-overview").exists()
        ):
            refresh(args.case.parent)
    except (OSError, KeyError, ValueError, TypeError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
