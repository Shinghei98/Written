"""Issue post-review interviews and retain evidence-linked, revision-specific benchmarks."""

from __future__ import annotations

import json
from collections import Counter

from ..model_v0 import store
from ..model_v0.benchmark import evaluate, profile
from ..model_v0.feedback import replay
from ..model_v0.intake import digest, encode, read
from . import PROTOCOL, WAVES
from .questions import _key, build_topics
from .records import (
    _time,
    import_context,
    import_interview,
    latest,
    now,
    revision,
    session,
)
from .study import check_lock, inspect_model, location, person, template


def _review(db):
    review = store.packet(db)
    events = [
        json.loads(p)
        for (p,) in db.execute("SELECT payload FROM feedback ORDER BY seq")
    ]
    return review, events, replay(review, events)


def _current(db):
    row = db.execute(
        "SELECT packet,signals FROM research.interview ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    return (json.loads(row[0]), json.loads(row[1])) if row else (None, {})


def prior_topics(folder):
    """Freeze only explicit judgments for the same person's next interview."""
    with session(folder) as db:
        _, _, states = _review(db)
        issued, _ = _current(db)
        response = latest(db, issued["packet_id"]) if issued else None
        details = {a["id"]: a for a in (response or {}).get("answers", [])}
        return [
            {
                **{k: s[k] for k in ("label", "kind", "truth", "priority")},
                **{
                    k: details.get(key, {}).get(k)
                    for k in ("importance", "time", "engagement", "conversation")
                },
            }
            for key, s in states.items()
            if s["truth"] != "unknown" and not s["hidden"]
        ]


def _issue(db, run, review, events, states, context):
    # Rendering a card without responding does not open a new interview.
    if not any(e["action"] in ("yes", "no", "skip", "correct", "add") for e in events):
        return None, {}
    basis = {
        "protocol": PROTOCOL,
        "packet": review["packet_id"],
        "context": revision(context),
        "responses": digest([e for e in events if e["action"] != "shown"]),
        "prior": digest(run["prior_topics"]),
    }
    questions = build_topics(review, states, context, run["prior_topics"])
    signals = questions.pop("signals")
    packet = {
        "schema": "written-interview-v2",
        "participant_id": review["participant_id"],
        "run_id": review["run_id"],
        "wave": run["wave"],
        **questions,
    }
    packet["packet_id"] = digest([basis, packet])
    db.execute(
        "INSERT OR IGNORE INTO research.interview VALUES(?,?,?,?,?)",
        (packet["packet_id"], now(), encode(packet), encode(signals), encode(basis)),
    )
    return packet, signals


def _changes(previous, states, ratings):
    """Compare only unambiguous matches and explicit answers on both visits."""

    def identity(row):
        return (_key(row["label"]), row["kind"])

    old = {identity(s): s for s in previous}
    before = Counter(identity(s) for s in previous)
    after = Counter(identity(s) for s in states.values())
    changes = {}
    for key, state in states.items():
        item = identity(state)
        if (
            before[item] != 1
            or after[item] != 1
            or state["hidden"]
            or state["truth"] == "unknown"
        ):
            continue
        values = {"truth": state["truth"], **ratings.get(key, {})}
        delta = {
            field: [old[item][field], values[field]]
            for field in ("truth", "importance", "time", "engagement", "conversation")
            if old[item].get(field)
            and values.get(field)
            and old[item][field] != values[field]
        }
        if delta:
            changes[key] = delta
    return changes


def _summarize(db, info, events, states, context, issued, flags, answers):
    m = evaluate(db)
    details = (answers or {}).get("answers", [])
    links = (answers or {}).get("connections", [])
    ratings = {a["id"]: a for a in details}
    live = info["research"]
    reasons = Counter(code for codes in flags.values() for code in codes)
    discrepancies = []
    for key, item in ratings.items():
        truth = states.get(key, {}).get("truth", "unknown")
        if (
            truth in ("true", "false")
            and item["accuracy"]
            and truth != item["accuracy"]
        ):
            discrepancies.append(key)
    # Review verdicts and interview dimensions are different observations.
    # An explicit conflict is evidence for discussion, never a new binary label.
    indexed = {r["id"]: r["rank"] for r in store.packet(db)["claims"]}
    rank_ratings = [
        (indexed[k], a["importance"])
        for k, a in ratings.items()
        if k in indexed
        and states[k]["origin"] == "model"
        and a["importance"] is not None
    ]
    m["research"] = {
        "protocol": PROTOCOL,
        "wave": live["wave"],
        "cohort": live["cohort"],
        "operation": live["operation"],
        "lock": live["lock"],
        "prior_wave": live["prior_wave"],
        "changes": _changes(live["prior_topics"], states, ratings),
        "context_id": revision(context),
        "timing": context["timing"] if context else None,
        "reflections": sum(bool(x.strip()) for x in context["reflection"].values())
        if context
        else 0,
        "review_revision": digest(events),
        "interview_id": issued["packet_id"] if issued else None,
        "response_id": revision(answers),
        "questions": len(issued["queue"]) if issued else 0,
        "signals": dict(reasons),
        "answers": len(details),
        "explained": sum(bool(a["explanation"].strip()) for a in details),
        "accuracy": dict(Counter(a["accuracy"] for a in details if a["accuracy"])),
        "participant_errors": dict(Counter(e for a in details for e in a["errors"])),
        "other_error_count": sum(bool(a["other"].strip()) for a in details),
        "importance": dict(
            Counter(
                str(a["importance"]) for a in details if a["importance"] is not None
            )
        ),
        "high_rank_low_rating": sum(
            rank <= 10 and rating <= 2 for rank, rating in rank_ratings
        ),
        "lower_rank_high_rating": sum(
            rank > 10 and rating >= 4 for rank, rating in rank_ratings
        ),
        "conflicting_answers": discrepancies,
        "connections": len(links),
        "verdicts": dict(Counter(c["verdict"] for c in links)),
        "origins": dict(Counter(c["origin"] for c in links)),
        "archived_responses": db.execute(
            "SELECT count(*) FROM research.response"
        ).fetchone()[0]
        - int(bool(answers)),
    }
    return m


def refresh(folder, doc=None):
    """Validate and persist before replacing any generated pages."""
    n = int(folder.parent.name.split("-")[1])
    ready = (folder / "model/case.sqlite3").exists()
    root = folder.parent.parent
    locked = check_lock(root, n)
    if locked and doc is not None:
        stamp = _time(read(root / "evaluation-lock.json")["frozen"])
        times = (
            [e["at"] for e in doc["events"]]
            if doc["schema"] == "written-feedback-v1"
            else [doc["at"]]
        )
        if any(_time(t) < stamp for t in times):
            raise ValueError("Evaluation response predates the freeze")
    with session(folder) as db:
        if doc is not None:
            schema = doc["schema"]
            if schema == "written-context-v2":
                import_context(db, doc, person(n), folder.name)
            elif schema == "written-feedback-v1" and ready:
                store.import_review(db, doc)
            elif schema == "written-interview-answers-v2" and ready:
                # A late reply belongs to the historical questions actually seen.
                row = db.execute(
                    "SELECT packet FROM research.interview WHERE id=?",
                    (doc["packet_id"],),
                ).fetchone()
                import_interview(db, doc, json.loads(row[0]) if row else None)
            else:
                raise ValueError("Unknown document or missing frozen model")
        context = latest(db)
        if not ready:
            return None
        info = store._meta(db)
        run = info["research"]
        if (
            info["participant_id"] != person(n)
            or run["wave"] != folder.name
            or run["lock"] != locked
        ):
            raise ValueError("Review in the wrong study folder")
        review, events, states = _review(db)
        issued, flags = _issue(db, run, review, events, states, context)
        response = latest(db, issued["packet_id"]) if issued else None
        metrics = _summarize(db, info, events, states, context, issued, flags, response)
        metrics["benchmark_id"] = digest(metrics)
        db.execute(
            "INSERT OR IGNORE INTO research.benchmark VALUES(?,?,?)",
            (metrics["benchmark_id"], now(), encode(metrics)),
        )
        draft = {"run_id": review["run_id"], "claims": profile(db)}
    if issued:
        store.publish(folder / "interview.html", template("interview", issued))
    store.publish(folder / "model/private-draft.json", encode(draft))
    store.publish(
        folder / "model/benchmark.json",
        json.dumps(metrics, ensure_ascii=False, indent=2),
    )
    return metrics


def receive(root, doc):
    if not isinstance(doc, dict) or not isinstance(doc.get("participant_id"), str):
        raise TypeError("Expected a participant download")
    key = doc["participant_id"]
    n = int(key.removeprefix("DATA-"))
    if person(n) != key:
        raise ValueError("Invalid study identifier")
    location(root, n, "baseline")
    check_lock(root, n)
    if doc.get("schema") == "written-feedback-v1":
        matches = []
        for w in WAVES:
            folder = location(root, n, w)
            if (folder / "model/case.sqlite3").is_file() and inspect_model(
                folder / "model"
            )["run_id"] == doc.get("run_id"):
                matches.append(folder)
        if len(matches) != 1:
            raise ValueError("Cannot locate the matching review")
        folder = matches[0]
    else:
        folder = location(root, n, doc["wave"])
        if not (folder / "context.html").is_file():
            raise ValueError("No such form issued")
    refresh(folder, doc)
    return folder
