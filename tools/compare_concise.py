"""Read private labels only after signing both inventories and card alignments."""
from __future__ import annotations

import argparse
from collections import Counter
import os
from pathlib import Path

import align_concept_cards as aligner
import compare_four_stage as previous
import concept_replay as cr
import concise_profile as cp
import conditional_questions as delivery
from written_ontology.sol_pipeline import _json


def loaded(cards, old, dest):
    first, second = [previous.read_locked(p, cards) for p in (old, dest)]
    if cp.digest(first["claims"]) != cr.recall.load(dest/"freeze.json")["claims"]:
        raise ValueError("Between-run source mismatch")
    index = {c["id"]: c for c in cards}
    # Only count events after locking. No original data was sent to the selector.
    for c in second["claims"]:
        c["event_count"] = len({index[k]["event"] for k in c["ids"] if index[k].get("event")})
        originals = [first["claims"][n-1] for n in c["primary"] + c["detail"]]
        if set(c["ids"]) != {k for r in originals for k in r["ids"]}:
            raise ValueError("Cross-claim citation")
    return first, second


def paths(old, dest, earlier, report):
    return [old/"new.json", dest/"new.json", earlier/"matched.json", report/"matched.json",
            report/"changes.json"]


def align(folder, old, dest, earlier, report, inventory):
    cards, _ = cr.snapshot(folder)
    first, second = loaded(cards, old, dest)
    anchors = cr.baseline(folder, inventory)
    signed = cr.recall.load(earlier/"alignment-lock.json")
    if any(cr.recall.sha(p) != signed[str(p.resolve())]
           for p in (old/"new.json", earlier/"matched.json")):
        raise ValueError("Earlier match inventory changed")
    aligner.as_card_rows(cr.recall.load(earlier/"matched.json"), anchors["questions"], first["questions"])
    for name, before in (("matched", anchors), ("changes", first)):
        delta = aligner.align(before, second, report)
        aligner.as_card_rows(delta, before["questions"], second["questions"])
        cr.write(report/(name+".json"), delta)
    if (first, second) != loaded(cards, old, dest):
        raise ValueError("Changed deck during comparison")
    cr.write(report/"lock.json", {str(p.resolve()): cr.recall.sha(p)
                                 for p in paths(old, dest, earlier, report)})

def trace(first, second, dest):
    proposed = cr.recall.load(dest/"provisional.json")
    local = {k for g in cr.recall.load(dest/"groups.json") for k in g["members"]}
    used = {k for g in proposed for k in g["primary"] + g["detail"]}
    lookup = {}
    for c in second["claims"]:
        for n in c["primary"] + c["detail"]:
            if n in lookup:
                raise ValueError("Multiple parents for original claim")
            if n == c["primary"][0]:
                label, comment = "Retained", "Primary evidence for the consolidated subject."
            elif n in c["primary"]:
                label, comment = "Merged", "Combined with other primary evidence for this subject."
            else:
                label, comment = "Supporting detail", "Kept beneath a broader subject without an independent card."
            lookup[n] = (c["rank"], c["label"], label, comment)
    result = []
    for n, c in enumerate(first["claims"], 1):
        why = ("Set aside in the first grouping." if n not in local else
               "Set aside during domain consolidation." if n not in used else
               "Set aside in the final overlap and relevance check.")
        rank, text, status, reason = lookup.get(n, (None, "", "Evidence only", why))
        result.append(dict(number=n, label=c["label"], status=status, target=rank,
                           new_text=text, reason=reason))
    return result


def display_map(mapping, questions, shown):
    output = []
    for r in mapping["previous"]:
        if r["target"] is not None:
            q = questions[r["target"]-1]
            r = dict(r, new_text=shown[q["id"]])
        output.append(r)
    return output


def grade(folder, old, dest, earlier, report, labels, output):
    from concise_wording import permitted
    from concept_replay_report import render
    lock = cr.recall.load(report/"lock.json")
    for p in paths(old, dest, earlier, report):
        if cr.recall.sha(p) != lock[str(p.resolve())]:
            raise ValueError("Inputs changed after matching")
    cards, _ = cr.snapshot(folder)
    first, second = loaded(cards, old, dest)
    deck = second["questions"]
    shown = cr.recall.load(report/"display.json")
    if (set(shown) != {q["id"] for q in deck} or any(
            not permitted(q["question"], shown[q["id"]], q["category"]) for q in deck)):
        raise ValueError("Different question in display inventory")
    comparison = cr.recall.load(report/"changes.json")
    delta = aligner.as_card_rows(comparison, first["questions"], deck)
    changes = display_map(comparison, deck, shown)
    before = cr.recall.load(earlier/"matched.json")["previous"]
    after = display_map(cr.recall.load(report/"matched.json"), deck, shown)
    ratings = previous.grade(cr.recall.load(labels), before, after)
    positions = {q["id"]: n for n, q in enumerate(deck, 1)}
    by_id = {c["id"]: c for c in second["claims"]}
    questions = [dict(number=n, question=shown[q["id"]], category=q["category"],
                      gate=f"If yes to #{positions[q['requires_yes']]}" if q.get("requires_yes") else "Opening",
                      claim=by_id[q["claim_ids"][0]]["label"], reason=q["reason"],
                      ids=", ".join(q["evidence_ids"])) for n, q in enumerate(deck, 1)]
    profile = [dict({k: c[k] for k in ("rank", "label", "kind", "confidence", "score", "source_count",
                                        "event_count", "reason")}, ids=", ".join(c["ids"]))
               for c in second["claims"]]
    originals = trace(first, second, dest)
    cr.write(report/"report.json", dict(judgments=ratings, cards=questions, claims=profile,
                                       changes=changes, original=originals))
    claim_delta = []
    for r, a in zip(originals, first["claims"], strict=True):
        b = second["claims"][r["target"]-1] if r["target"] else None
        claim_delta.append(dict(old_id=a["id"], new_id=b["id"] if b else None, related=[],
                                status={"Retained":"retained", "Merged":"merged",
                                        "Supporting detail":"detail", "Evidence only":"archived"}[r["status"]],
                                note=r["reason"], shared=len(set(a["ids"]) & set(b["ids"])) if b else 0))
    display = dict(second, questions=[dict(q, question=shown[q["id"]], gate=t["gate"])
                                     for q, t in zip(deck, questions, strict=True)])
    html = render(dict(model=second["model"], old=first, new=display, consolidated=True,
                       claim_delta=claim_delta, card_delta=delta, evidence=list(cr.context_index(cards).values())))
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with output.open("w", encoding="utf-8-sig") as f:
        output.chmod(0o600)
        f.write(html)
    return dict(Counter(r["change"] for r in ratings))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("snapshot","old","dest","earlier","report"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--html", type=Path)
    args = parser.parse_args()
    work = (args.snapshot, args.old, args.dest, args.earlier, args.report)
    if args.inventory and not args.labels and not args.html:
        from concise_wording import display_questions
        display_questions(cr.recall.load(args.dest/"new.json")["questions"], args.report)
        align(*work, args.inventory)
    elif args.labels and args.html and not args.inventory:
        print(_json(grade(*work, args.labels, args.html)))
    else:
        parser.error("Align with --inventory before scoring with --labels and --html")

