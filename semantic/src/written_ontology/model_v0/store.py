"""One SQLite file per review. Immutable originals and separate append-only responses."""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .catalog import index_terms
from .feedback import merge_events, replay
from .intake import digest, encode, load_frozen
from .release import VERSION, WEIGHTS_SHA256
from .scoring import score_candidates

HERE = Path(__file__).resolve().parent
ONTOLOGY = HERE.parents[2] / "ontology"
SCHEMA = """
CREATE TABLE meta(name TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE evidence(id TEXT PRIMARY KEY, stable_id TEXT NOT NULL, source TEXT NOT NULL,
  action TEXT NOT NULL, event TEXT, day TEXT, payload TEXT NOT NULL);
CREATE INDEX event_lookup ON evidence(event);
CREATE TABLE candidate(id TEXT PRIMARY KEY, kind TEXT NOT NULL, original_position INTEGER UNIQUE,
  original TEXT NOT NULL, rank INTEGER UNIQUE, scored TEXT, reason_held TEXT);
CREATE TABLE citation(claim_id TEXT REFERENCES candidate, evidence_id TEXT REFERENCES evidence,
  counted INTEGER NOT NULL, PRIMARY KEY(claim_id,evidence_id));
CREATE TABLE proposal(id TEXT PRIMARY KEY, final_id TEXT REFERENCES candidate, payload TEXT NOT NULL);
CREATE TABLE concept(id TEXT PRIMARY KEY,label TEXT NOT NULL,origin TEXT NOT NULL);
CREATE TABLE alias(text TEXT PRIMARY KEY,concept_id TEXT REFERENCES concept);
CREATE TABLE relation(subject TEXT REFERENCES concept,predicate TEXT,object TEXT REFERENCES concept,
  PRIMARY KEY(subject,predicate,object));
CREATE TABLE claim_topic(claim_id TEXT REFERENCES candidate, concept_id TEXT REFERENCES concept,
  route TEXT NOT NULL,PRIMARY KEY(claim_id,concept_id));
CREATE TABLE queue(position INTEGER PRIMARY KEY,claim_id TEXT UNIQUE REFERENCES candidate,
  reason TEXT NOT NULL,probability REAL NOT NULL);
CREATE TABLE feedback(seq INTEGER PRIMARY KEY,event_id TEXT UNIQUE NOT NULL,claim_id TEXT NOT NULL,
  action TEXT NOT NULL,at TEXT NOT NULL,payload TEXT NOT NULL);
CREATE TABLE reference(id TEXT PRIMARY KEY,category TEXT NOT NULL,payload TEXT NOT NULL);
CREATE TABLE decision(claim_id TEXT PRIMARY KEY,label TEXT NOT NULL,kind TEXT,origin TEXT,truth TEXT,
  review TEXT,hidden INTEGER,priority INTEGER,version INTEGER);
CREATE VIEW private_draft AS SELECT * FROM decision WHERE hidden=0 AND truth!='false';
CREATE VIEW judged_examples AS
  SELECT c.id, c.kind, c.rank, json_extract(c.scored,'$.features') AS features,
    d.truth, d.priority, d.hidden FROM candidate c JOIN decision d ON d.claim_id=c.id
  WHERE d.origin='model' AND d.truth!='unknown' AND d.version=0;
"""


def publish(file, text):
    with tempfile.NamedTemporaryFile(
        dir=file.parent, mode="w", encoding="utf-8", delete=False
    ) as out:
        out.write(text)
    Path(out.name).replace(file)


def render(template, placeholder, data):
    text = (HERE / template).read_text(encoding="utf-8")
    if text.count(placeholder) != 1:
        raise ValueError("Invalid review template")
    return text.replace(
        placeholder,
        encode(data)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026"),
    )


def participant_key(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value):
        raise ValueError("Use a short opaque participant key")
    return value


def write_context(destination, participant):
    publish(
        destination,
        render(
            "context.html",
            "__CONTEXT_ID__",
            {"participant_id": participant_key(participant)},
        ),
    )


def choose(rows, seed):
    """Top ten plus reproducible sampling without replacement in disjoint lower strata."""
    top = rows[:10]
    rest = rows[10:]

    def single(c):
        f = c["features"]
        return f["independent_events"] == 1 and not f["unknown_event_count"]

    bins = [
        ("top", top, 10),
        ("single", [r for r in rest if single(r)], 5),
        (
            "uncertain",
            [r for r in rest if not single(r) and r["confidence"] == "tentative"],
            5,
        ),
    ]
    cards = []
    for name, group, n in bins:
        chosen = sorted(group, key=lambda c: digest([seed, c["id"]]))[:n]
        for claim in chosen:
            cards.append(
                (
                    claim,
                    {
                        "id": claim["id"],
                        "reason": name,
                        "probability": len(chosen) / len(group),
                    },
                )
            )
    cards.sort(
        key=lambda p: (
            p[0]["confidence"] == "tentative",
            -p[0]["support_score"],
            p[0]["rank"],
        )
    )
    return [info for _, info in cards]


def _meta(db):
    return {k: json.loads(v) for k, v in db.execute("SELECT name,payload FROM meta")}


def packet(db):
    info = _meta(db)
    fields = {k: info[k] for k in ("participant_id", "run_id", "model_version")}
    claims = []
    for (s,) in db.execute(
        "SELECT scored FROM candidate WHERE rank IS NOT NULL ORDER BY rank"
    ):
        data = json.loads(s)
        item = {
            k: data[k]
            for k in (
                "id",
                "label",
                "kind",
                "ids",
                "reason",
                "confidence",
                "rank",
                "support_score",
                "importance_score",
                "features",
                "explanation",
            )
        }
        item["contributions"] = [
            {
                **{
                    k: v[k]
                    for k in (
                        "source",
                        "family",
                        "weight",
                        "actions",
                        "counted_ids",
                        "event_count",
                    )
                },
                "votes": [
                    {
                        k: vote[k]
                        for k in ("id", "weight", "recency_weight", "action_weight")
                    }
                    for vote in v["votes"]
                ],
            }
            for v in data["contributions"]
        ]
        claims.append(item)
    # Only the evidence for reviewable claims goes into the participant file.
    evid = []
    for (s,) in db.execute("""SELECT payload FROM evidence WHERE id IN
            (SELECT evidence_id FROM citation JOIN candidate ON claim_id=id WHERE rank IS NOT NULL)
            ORDER BY id"""):
        row = json.loads(s)
        evid.append(
            {
                k: row.get(k)
                for k in ("id", "action", "context", "date", "event", "source")
            }
        )
    queue = [
        {"id": i, "reason": r, "probability": p}
        for i, r, p in db.execute(
            "SELECT claim_id,reason,probability FROM queue ORDER BY position"
        )
    ]
    packet = dict(
        fields, schema="written-review-v1", claims=claims, evidence=evid, queue=queue
    )
    pid = digest(packet)
    if pid != info.get("packet_id", pid):
        raise ValueError("Review snapshot changed")
    return dict(packet, packet_id=pid)


def _write_state(db, states):
    db.execute("DELETE FROM decision")
    db.executemany(
        """INSERT INTO decision VALUES
        (:claim_id,:label,:kind,:origin,:truth,:review,:hidden,:priority,:version)""",
        states.values(),
    )


def _populate(db, participant, report, trace, info, ontology, model_version, scorer):
    db.executescript(SCHEMA)
    info.update(
        participant_id=participant,
        model_version=model_version,
        weights_sha256=WEIGHTS_SHA256
        if scorer is score_candidates and model_version == VERSION
        else None,
        model=report["model"],
        use="private evaluation",
        shared_training=False,
        code_sha256=digest(
            {f.name: f.read_text(encoding="utf-8") for f in HERE.glob("*.py")}
        ),
        snapshot=report["snapshot"],
        coverage=report.get("coverage", {}),
        versions=report.get("versions", {}),
        built_at=datetime.now(UTC).isoformat(),
    )
    cards, claims = report["evidence"], report["claims"]
    for c in cards:
        db.execute(
            "INSERT INTO evidence VALUES(?,?,?,?,?,?,?)",
            (
                c["id"],
                c["stable_id"],
                c["source"],
                c["action"],
                c.get("event"),
                c.get("date"),
                encode(c),
            ),
        )
    ordered = scorer(
        [c.copy() for c in claims if c["kind"] in ("interest", "experience")],
        cards,
        as_of=report["snapshot"][:10],
    )
    scored = {}
    for item in ordered:
        if item["features"]["counted_votes"]:
            item["rank"] = len(scored) + 1
            scored[item["id"]] = item
    if not scored:
        raise ValueError("No supported candidate records")
    for pos, c in enumerate(claims, 1):
        row = scored.get(c["id"])
        reason = (
            None
            if row
            else ("outside scope" if c["kind"] == "pattern" else "no eligible action")
        )
        db.execute(
            "INSERT INTO candidate VALUES(?,?,?,?,?,?,?)",
            (
                c["id"],
                c["kind"],
                pos,
                encode(c),
                row["rank"] if row else None,
                encode(row) if row else None,
                reason,
            ),
        )
        counted = (
            {i for src in row["contributions"] for i in src["counted_ids"]}
            if row
            else set()
        )
        db.executemany(
            "INSERT INTO citation VALUES(?,?,?)",
            [(c["id"], i, i in counted) for i in c["ids"]],
        )
    for key, p in trace.items():
        db.execute(
            "INSERT INTO proposal VALUES(?,?,?)", (key, p.get("final_id"), encode(p))
        )
    info["ontology_sha256"] = index_terms(db, ontology, participant, scored.values())
    info["run_id"] = digest(
        [participant, info["input_sha256"], model_version, info["ontology_sha256"]]
    )[:24]
    for n, c in enumerate(choose(list(scored.values()), info["run_id"]), 1):
        db.execute(
            "INSERT INTO queue VALUES(?,?,?,?)",
            (n, c["id"], c["reason"], c["probability"]),
        )
    db.executemany(
        "INSERT INTO meta VALUES(?,?)", [(k, encode(v)) for k, v in info.items()]
    )
    review = packet(db)
    db.execute("INSERT INTO meta VALUES('packet_id',?)", (encode(review["packet_id"]),))
    _write_state(db, replay(review, []))
    return review


def prepare(
    source,
    destination,
    participant,
    *,
    ontology=ONTOLOGY,
    scorer=score_candidates,
    version=VERSION,
):
    """Build in a private staging directory and never overwrite prior answers."""
    participant_key(participant)
    if destination.exists():
        raise FileExistsError("Choose a new destination for each version")
    report, trace, info = load_frozen(source)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp) / "run"
        root.mkdir(mode=0o700)
        path = root / "case.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            review = _populate(
                db, participant, report, trace, info, ontology, version, scorer
            )
        path.chmod(0o600)
        publish(root / "review.html", render("review.html", "__WRITTEN_DATA__", review))
        write_context(root / "context.html", participant)
        root.rename(destination)
    return review


@contextmanager
def connect(root):
    path = root / "case.sqlite3"
    if not path.is_file():
        raise ValueError("Expected an existing private case")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        yield db


def import_review(db, payload):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    saved = packet(db)
    if (
        set(payload) != {"schema", "participant_id", "run_id", "packet_id", "events"}
        or payload["schema"] != "written-feedback-v1"
        or any(
            payload[k] != saved[k] for k in ("packet_id", "run_id", "participant_id")
        )
    ):
        raise ValueError("The feedback does not belong to this participant and run")
    old = [
        json.loads(p)
        for (p,) in db.execute("SELECT payload FROM feedback ORDER BY seq")
    ]
    merged = merge_events(old, payload["events"], snapshot=True)
    states = replay(saved, merged)
    for event in merged[len(old) :]:
        db.execute(
            "INSERT INTO feedback(event_id,claim_id,action,at,payload) VALUES(?,?,?,?,?)",
            (
                event["event_id"],
                event["claim_id"],
                event["action"],
                event["at"],
                encode(event),
            ),
        )
    _write_state(db, states)
    return len(merged) - len(old)


def import_reference(db, document):
    if (
        set(document)
        != {"schema", "participant_id", "timing", "original", "reflection", "at"}
        or document["schema"] != "written-reference-v1"
        or document["participant_id"] != _meta(db)["participant_id"]
        or document["timing"] not in ("unknown", "before", "after")
        or set(document["reflection"])
        != {"priorities", "history", "misleading", "missing", "connections"}
        or not all(
            isinstance(v, str)
            for v in [document["original"], *document["reflection"].values()]
        )
        or datetime.fromisoformat(document["at"]).tzinfo is None
    ):
        raise ValueError("Invalid private reference")
    db.execute(
        "INSERT OR IGNORE INTO reference VALUES(?, 'participant',?)",
        (digest({k: v for k, v in document.items() if k != "at"}), encode(document)),
    )
