"""Local candidate updates and participant-held-out checks. No live data access."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path

import card_learning as learning
import topic_pairs
from card_learning_deck import project, read_deck
from concept_replay import write
from written_ontology.question_concepts import question_id

SUFFIX = ".card-learning.json"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def register(folder, run):
    learning._check(run)
    write(folder/"decks"/(run["receipt"] + SUFFIX), run)


def receive(folder, events, *, synthetic=False):
    """Operator-side accepted responses only. Never infer a receipt for an old tap."""
    roster = load(folder/("roster" + SUFFIX))
    path = folder/("responses" + SUFFIX)
    history = load(path) if path.exists() else []
    seen = {learning.digest(row) for row in history}
    runs = {p.name.removesuffix(SUFFIX):load(p) for p in (folder/"decks").glob("*" + SUFFIX)}
    for event in events:
        run = runs.get(event.get("receipt"))
        if not run or run["receipt"] != event["receipt"]:
            raise ValueError("Missing original delivery receipt")
        p = run["participant"]
        grant = roster.get(p, {})
        if not learning.allowed(run, grant, synthetic=synthetic):
            raise ValueError("Ineligible feedback")
        card = next((c for c in run["deck"]["cards"] if c["id"] == event.get("question_id")), None)
        if (not card or p != event.get("participant") or run["import_id"] != event.get("import_id")
                or event.get("concept_key", card["concept"]) != card["concept"]
                or event.get("response") not in ("yes","no","neutral","withdraw")
                or event.get("origin") not in ("live","edit")
                or datetime.fromisoformat(event["answered_at"]).tzinfo is None):
            raise ValueError("Invalid explicit card response")
        row = {k:event[k] for k in ("participant","import_id","receipt","question_id",
                                    "answered_at","response","origin")}
        if learning.swipe_favourite(event):
            row["favourite"] = True
        key = learning.digest(row)
        if key not in seen:
            history.append(row)
            seen.add(key)
    # Validate all inputs before replacing any files. This is a single-writer study.
    return refresh(folder, synthetic=synthetic, updated=history)


def refresh(folder, *, synthetic=False, evaluate_sha=None, updated=None):
    roster = load(folder/("roster" + SUFFIX))
    path = folder/("responses" + SUFFIX)
    swipes = load(path) if updated is None else updated
    runs = [load(p) for p in sorted((folder/"decks").glob("*" + SUFFIX))]
    if not runs or any((r["corpus"] == "fixture") != synthetic for r in runs):
        raise ValueError("Use separate directories for research and synthetic fixtures")
    if any(g["split"] not in {"development", "evaluation"} for g in roster.values()):
        raise ValueError("Assign each participant to one study split")
    labels, audit = learning.collect(runs, swipes, roster, synthetic=synthetic)
    model = learning.train(labels)
    candidate = folder/("candidate" + SUFFIX)
    if evaluate_sha is not None:
        if model["sha256"] != evaluate_sha or model != load(candidate):
            raise ValueError("The frozen model, code or development inputs changed")
        test, coverage = learning.collect(runs, swipes, roster, synthetic=synthetic, split="evaluation")
        metrics = learning.evaluate(model, test)
        result = dict(sha256=evaluate_sha, coverage=coverage, held_out=metrics)
        write(folder/("evaluation" + SUFFIX), result)
        return result
    shadow, peers = {}, {}
    for r in runs:
        person = r["participant"]
        p = roster.get(person, {})
        if p.get("split") == "development" and learning.allowed(r, p, synthetic=synthetic):
            # Apply own history exactly once, as the personal adjustment.
            if person not in peers:
                peers[person] = learning.train([x for x in labels if x["participant"] != person])
            shadow[r["receipt"]] = learning.recommend(r, labels, peers[person])
    if updated is not None:
        write(path, updated)
    write(candidate, model)
    result = dict(sha256=model["sha256"], coverage=audit, tasks={
        k:dict(people=h["people"], labels=h["labels"]) for k,h in model["heads"].items()})
    write(folder/("shadow" + SUFFIX), dict(result, queues=shadow))
    return result


def example(folder):
    """Fictional reviews. Change one person's answer and observe a new candidate."""
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("Use an empty directory for the example")
    roster, swipes = {}, []
    for n, answers in enumerate([
        ("yes", "neutral", "yes"), ("no", "neutral", "no"),
        ("yes", "yes", "yes"), ("no", "neutral", "yes"),
        ("yes", "no", "neutral")], 1):
        person = f"fixture-{n}"
        roster[person] = dict(split="evaluation" if n == 5 else "development")
        claims, questions = [], []
        for i, (subject, family) in enumerate([
                ("ceramics", "activity"), ("urban planning", "field"),
                ("illustration", "activity"), ("textiles", "field"), ("weaving", "activity")]):
            text = f"Are you interested in {subject}?"
            ratings = dict.fromkeys(learning.DIMENSIONS, "medium")
            ratings["commitment"] = "high" if family == "activity" else "unknown"
            claim = dict(id=f"C{i}", ids=[f"E{n}.{i}"], category="topic", family=family,
                         dimensions=ratings, counts=dict(events=1 if i % 2 else 2))
            claims.append(claim)
            questions.append(dict(id=question_id(text), question=text, intent="concept_preference",
                                  category="topic", claim_ids=[claim["id"]], evidence_ids=claim["ids"]))
        deck = project(dict(claims=claims, questions=questions), [dict(sources=["photos"])],
                       "fictional-v1", learning.digest(claims))
        run = learning.freeze(deck, person, "visit-1", synthetic=True, split=roster[person]["split"])
        register(folder, run)
        for i, response in enumerate(answers):
            stamp = datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=i)
            swipes.append(dict(participant=person, import_id=run["import_id"], receipt=run["receipt"],
                               question_id=questions[i]["id"], origin="live",
                               answered_at=stamp.isoformat(), response=response))
    write(folder/("roster" + SUFFIX), roster)
    first = receive(folder, swipes, synthetic=True)
    correction = dict(swipes[0], response="no", origin="edit", answered_at="2025-02-01T12:00:00Z")
    revised = receive(folder, [correction], synthetic=True)
    return dict(previous=first["sha256"], revised=revised,
                evaluation=refresh(folder, synthetic=True, evaluate_sha=revised["sha256"]))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("demo", "freeze", "receive", "update", "evaluate"):
        p = commands.add_parser(name)
        p.add_argument("folder", type=Path)
        if name == "freeze":
            p.add_argument("participant")
            p.add_argument("import_id")
            p.add_argument("frozen", type=Path)
            p.add_argument("deck", type=Path)
            p.add_argument("--snapshot", type=Path)
            p.add_argument("--topic-pairs", action="store_true",
                           help="Offer one independently answerable child per eligible broad topic")
        elif name == "evaluate":
            p.add_argument("sha256")
        elif name == "receive":
            p.add_argument("events", type=Path)
    args = parser.parse_args()
    if args.command == "demo":
        result = example(args.folder)
    elif args.command == "freeze":
        roster = load(args.folder/("roster" + SUFFIX))
        grant = roster.get(args.participant, {})
        deck = read_deck(args.frozen, args.deck, args.snapshot)
        if args.topic_pairs:
            deck = dict(deck, cards=topic_pairs.arrange(deck["cards"], args.participant))
        run = learning.freeze(deck,
                              args.participant, args.import_id, split=grant.get("split"))
        if not learning.allowed(run, grant):
            raise ValueError("No current training grant covering this exact inventory")
        register(args.folder, run)
        result = dict(receipt=run["receipt"], cards=len(run["deck"]["cards"]))
        if args.topic_pairs:
            result["opening"] = [c["id"] for c in learning.delivery.visible_questions(deck["cards"], {})]
    elif args.command == "receive":
        result = receive(args.folder, load(args.events))
    else:
        result = refresh(args.folder, evaluate_sha=getattr(args, "sha256", None))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
