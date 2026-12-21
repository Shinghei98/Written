"""Offline comparison. No previous deck or evaluation notes reach the readers."""
import argparse
from collections import Counter
from pathlib import Path

import concise_profile as cp
import concept_replay as cr
import topic_interests as topics
from topic_review_report import generate
from written_ontology.sol_questions import _norm

LABELS = {"inferred":"Inferred", "ask":"Ask", "hold":"On hold", "reject":"Rejected"}


def comparison(previous, decisions, annotations):
    before = {c["rank"]:c for c in previous["claims"] if c["category"] == "topic"}
    asked = {i for q in previous["questions"] if q["category"] == "topic" for i in q["claim_ids"]}
    by_number = {d["id"]:d for d in decisions}
    by_name = {_norm(d["subject"]):d["id"] for d in decisions}
    notes = {a["rank"]:a for a in annotations.get("prior",[])}
    if not notes.keys() <= before.keys() or len(notes) != len(annotations.get("prior",[])):
        raise ValueError("Prior reference must be a unique original topic rank")

    def targets(numbers):
        if len(set(numbers)) != len(numbers) or not set(numbers) <= by_number.keys():
            raise ValueError("Invalid topic comparison target")
        return [by_number[i] for i in numbers]

    def summary(matches):
        return " · ".join(f"#{d['id']} {d['subject']} ({LABELS[d['status']]})"
                          for d in matches) or "No matching subject"

    changes = []
    for rank,c in before.items():
        key = _norm(c["subject"])
        fallback = [by_name[key]] if key in by_name else []
        annotation = notes.get(rank,{})
        matches = targets(annotation.get("topics",fallback))
        explanation = annotation.get("note", "Exact wording match." if matches else
                                     "No exact wording match. Related topics may use different labels.")
        old = set(c["primary"]+c["detail"])
        shared = old.intersection(n for d in matches for n in d["refs"])
        overlap = f"{len(shared)} of {len(old)} previous claim rows cited here."
        label = "Card" if c["id"] in asked else "Profile only"
        changes.append(dict(before=f"{c['subject']} ({label}, {c['confidence']})",
                            after=summary(matches), note=f"{explanation} {overlap}"))
    for a in annotations.get("review",[]):
        changes.append(dict(before="Discussion · "+a["subject"], after=summary(targets(a["topics"])),
                            note=a["note"]))
    return changes


def report(path, dest, prior, out, notes=None):
    current = topics.locked(path,dest)
    rows, fingerprint = cp.frozen(path)
    seal = cr.recall.load(prior/"freeze.json")
    if (seal["input"] != fingerprint or seal["claims"] != cp.digest(rows) or
            seal["output"] != cr.recall.sha(prior/"new.json")):
        raise ValueError("Different baseline or altered output")
    previous = cr.recall.load(prior/"new.json")
    decisions = cr.recall.load(dest/"decisions.json")
    annotations = cr.recall.load(notes) if notes else {}
    if notes and annotations["output"] != cr.recall.sha(dest/"new.json"):
        raise ValueError("Comparison notes are for a different review")
    changes = comparison(previous, decisions, annotations)
    if len(current["questions"]) != sum(d["status"] == "ask" for d in decisions):
        raise ValueError("Question count mismatch")
    generate(out, decisions, rows, changes)
    return Counter(d["status"] for d in decisions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen","topics","prior","html"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--notes", type=Path)
    args = parser.parse_args()
    print(report(args.frozen, args.topics, args.prior, args.html, args.notes))
