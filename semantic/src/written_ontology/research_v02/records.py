"""Per-wave append-only responses. No answer table is opened by the ranker."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from ..model_v0.intake import digest, encode

REFLECTION = {
    "importance",
    "history",
    "motivation",
    "expertise",
    "participation",
    "social",
    "influence",
    "distortion",
    "missing",
    "connections",
}
SCALES = {
    "accuracy": ("true", "false", "partial", "unsure"),
    "relationship": ("interest", "experience", "both"),
    "time": ("current", "past", "aspirational"),
    "engagement": ("active", "passive", "both"),
    "conversation": ("low", "medium", "high"),
}
ERRORS = {
    "false_positive",
    "false_negative",
    "overweighted",
    "underweighted",
    "temporal",
    "relationship",
    "attribution",
    "context",
    "coverage",
    "connection",
    "granularity",
}

DDL = """
CREATE TABLE IF NOT EXISTS research.context_answer (
 id TEXT PRIMARY KEY, captured TEXT NOT NULL, received TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS research.interview (
 id TEXT PRIMARY KEY, issued TEXT NOT NULL, packet TEXT NOT NULL, signals TEXT NOT NULL,
 basis TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS research.response (
 id TEXT PRIMARY KEY, packet_id TEXT NOT NULL REFERENCES interview,
 captured TEXT NOT NULL, received TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS research.discrepancy_explanation (
 revision TEXT REFERENCES response, topic TEXT, explanation TEXT, accuracy TEXT,
 relationship TEXT, importance INTEGER, period TEXT, engagement TEXT, conversation TEXT,
 errors TEXT, other TEXT, PRIMARY KEY(revision,topic));
CREATE TABLE IF NOT EXISTS research.latent_connection (
 revision TEXT REFERENCES response, position INTEGER, origin TEXT, verdict TEXT,
 explanation TEXT, PRIMARY KEY(revision,position));
CREATE TABLE IF NOT EXISTS research.connection_topic (
 revision TEXT, position INTEGER, topic TEXT, PRIMARY KEY(revision,position,topic),
 FOREIGN KEY(revision,position) REFERENCES latent_connection);
CREATE TABLE IF NOT EXISTS research.benchmark (
 id TEXT PRIMARY KEY, generated TEXT NOT NULL, payload TEXT NOT NULL);
"""


def now():
    return datetime.now(UTC).isoformat()


@contextmanager
def session(folder):
    """Keep model review changes and research data in a single transaction."""
    case = folder / "model" / "case.sqlite3"
    journal = folder / "responses.sqlite3"
    with closing(sqlite3.connect(case if case.is_file() else ":memory:")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("ATTACH DATABASE ? AS research", (str(journal),))
        journal.chmod(0o600)
        db.executescript(DDL)
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def _shape(obj, keys):
    if not isinstance(obj, dict) or set(obj) != keys:
        raise ValueError("Incorrect or incomplete research fields")


def _time(value):
    if not isinstance(value, str):
        raise TypeError("Missing capture time")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Capture time requires a timezone")
    return stamp.astimezone(UTC)


def _text(value):
    if not isinstance(value, str):
        raise TypeError("Expected a text field")
    value.encode("utf-8")
    return value.strip()


def _distinct(values, allowed):
    if (
        not isinstance(values, list)
        or not all(isinstance(x, str) and x in allowed for x in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError("Repeated or unrecognized topic or error")


def latest(db, packet_id=None):
    if packet_id is None:
        row = db.execute(
            "SELECT payload FROM research.context_answer ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    else:
        row = db.execute(
            "SELECT payload FROM research.response WHERE packet_id=? ORDER BY rowid DESC LIMIT 1",
            (packet_id,),
        ).fetchone()
    return json.loads(row[0]) if row else None


def revision(doc):
    return digest(doc) if doc else None


def _new(db, doc, table, previous):
    stamp = _time(doc["at"])
    if db.execute(
        f"SELECT 1 FROM research.{table} WHERE id=?", (revision(doc),)
    ).fetchone():
        return False
    if previous and {**previous, "at": doc["at"]} == doc:
        return False
    if previous and stamp <= _time(previous["at"]):
        raise ValueError(
            "A newer or concurrent response already exists. Keep the original downloads."
        )
    return True


def import_context(db, doc, participant, wave):
    _shape(
        doc,
        {
            "schema",
            "participant_id",
            "wave",
            "timing",
            "original",
            "reflection",
            "topics",
            "at",
        },
    )
    if (
        doc["schema"] != "written-context-v2"
        or doc["participant_id"] != participant
        or doc["wave"] != wave
        or doc["timing"] not in ("before", "after", "unknown")
    ):
        raise ValueError("Wrong person, wave or context timing")
    _shape(doc["reflection"], REFLECTION)
    for value in [doc["original"], doc["topics"], *doc["reflection"].values()]:
        _text(value)
    if not _new(db, doc, "context_answer", latest(db)):
        return False
    db.execute(
        "INSERT INTO research.context_answer VALUES(?,?,?,?)",
        (revision(doc), doc["at"], now(), encode(doc)),
    )
    return True


def import_interview(db, doc, issued):
    _shape(
        doc,
        {
            "schema",
            "participant_id",
            "wave",
            "run_id",
            "packet_id",
            "at",
            "answers",
            "connections",
        },
    )
    if (
        doc["schema"] != "written-interview-answers-v2"
        or not issued
        or any(
            doc[k] != issued[k]
            for k in ("participant_id", "wave", "run_id", "packet_id")
        )
    ):
        raise ValueError(
            "Interview belongs to a different person, wave or review revision"
        )
    if not isinstance(doc["answers"], list) or not isinstance(doc["connections"], list):
        raise TypeError("Expected lists of answers and connections")
    valid = {t["id"] for t in issued["topics"]}
    seen = set()
    for item in doc["answers"]:
        _shape(item, {"id", "explanation", "importance", "errors", "other", *SCALES})
        key = item["id"]
        if not isinstance(key, str) or key not in valid or key in seen:
            raise ValueError("Unknown or repeated interview topic")
        seen.add(key)
        for field, choices in SCALES.items():
            if item[field] not in ("", *choices):
                raise ValueError("Invalid interview dimension")
        score = item["importance"]
        if score is not None and (type(score) is not int or not 1 <= score <= 5):
            raise ValueError("Importance must be 1 to 5 or unanswered")
        _distinct(item["errors"], ERRORS)
        _text(item["other"])
        _text(item["explanation"])
    for link in doc["connections"]:
        _shape(link, {"topics", "origin", "verdict", "explanation"})
        _distinct(link["topics"], valid)
        if (
            len(link["topics"]) < 2
            or link["origin"] not in ("model", "participant", "interviewer")
            or link["verdict"] not in ("confirmed", "rejected", "uncertain")
            or not _text(link["explanation"])
        ):
            raise ValueError(
                "A connection needs two topics, origin, status and explanation"
            )
    pid = issued["packet_id"]
    if not _new(db, doc, "response", latest(db, pid)):
        return False
    rid = revision(doc)
    db.execute(
        "INSERT INTO research.response VALUES(?,?,?,?,?)",
        (rid, pid, doc["at"], now(), encode(doc)),
    )
    for item in doc["answers"]:
        db.execute(
            "INSERT INTO research.discrepancy_explanation VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                rid,
                item["id"],
                item["explanation"],
                item["accuracy"],
                item["relationship"],
                item["importance"],
                item["time"],
                item["engagement"],
                item["conversation"],
                encode(item["errors"]),
                item["other"],
            ),
        )
    for idx, link in enumerate(doc["connections"], 1):
        db.execute(
            "INSERT INTO research.latent_connection VALUES(?,?,?,?,?)",
            (rid, idx, link["origin"], link["verdict"], link["explanation"]),
        )
        db.executemany(
            "INSERT INTO research.connection_topic VALUES(?,?,?)",
            [(rid, idx, t) for t in link["topics"]],
        )
    return True
