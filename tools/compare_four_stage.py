"""Post-freeze comparison. Match unique labels and relationships offline."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import os
from pathlib import Path

import align_concept_cards as aligner
import concept_replay as cr
from concept_replay_report import render
from concise_profile import digest
import run_sol_analysis as sol
from written_ontology.sol_pipeline import _json
from written_ontology.sol_questions import _norm

SAME = ("Same", "Reworded")
ABSENT = ("Claim only", "No match")
CHANGES = {(True, False): "Lost", (False, True): "Gained", (True, True): "Both",
           (False, False): "Neither"}


def read_locked(folder, cards):
    lock = cr.recall.load(folder/"freeze.json")
    if digest(cards) != lock["input"] or cr.recall.sha(folder/"new.json") != lock["output"]:
        raise ValueError("Different input or changed output")
    for path, signature in lock.get("artifacts", {}).items():
        if cr.recall.sha(folder/path) != signature:
            raise ValueError("Stage changed after freezing")
    return cr.recall.load(folder/"new.json")


def exact_match(before, after, subset=None):
    """Pair unique normalized labels only when the archived relationship also matches."""
    lookup = defaultdict(list)
    for n, claim in enumerate(after, 1):
        lookup[claim["kind"], _norm(claim["label"])].append(n)
    result = {}
    for n, claim in enumerate(before, 1):
        if subset is None or n in subset:
            matches = lookup[claim["kind"], _norm(claim["label"])]
            result[n] = (matches[0], "same") if len(matches) == 1 else (0, "none")
    return result


def compare_claims(old, new, dest):
    forward = exact_match(old, new)
    # Find splits too. A forward match is allowed to point at only one new row.
    unmatched = set(range(1, len(new)+1)) - {m for m, _ in forward.values()}
    reverse = exact_match(new, old, unmatched)
    rows = []
    old_by_key = defaultdict(set)
    new_by_key = defaultdict(set)
    for side, items in ((old_by_key, old), (new_by_key, new)):
        for c in items:
            for k in c["ids"]:
                side[k].add(c["id"])
    def append(i, j, scope, other_direction=False):
        a, b = old[i-1] if i else {}, new[j-1] if j else {}
        status = {"same": "same", "equivalent": "reworded", "none": "previous" if i else "new"
                  }.get(scope, "refocused")
        related = old_by_key if j else new_by_key
        peers = sorted({k for key in (b or a)["ids"] for k in related[key]} - {a.get("id")})
        shared = len(set(a.get("ids", ())) & set(b.get("ids", ())))
        if other_direction:
            scope = {"narrower": "broader", "broader": "narrower"}.get(scope, scope)
        note = {"broader": "Broader subject in the new profile.",
                "narrower": "More specific subject in the new profile.",
                "relationship": "The new profile describes a different relationship."}.get(scope, "")
        rows.append(dict(old_id=a.get("id"), new_id=b.get("id"), shared=shared,
                         status=status, related=peers, note=note))
    recovered = {i for i, _ in reverse.values() if i}
    for i, (j, scope) in sorted(forward.items()):
        if j or i not in recovered:
            append(i, j, scope)
    for j, (i, scope) in sorted(reverse.items()):
        append(i, j, scope, True)
    for side, inventory in (("old_id", old), ("new_id", new)):
        if {r[side] for r in rows if r[side]} != {c["id"] for c in inventory}:
            raise ValueError("Incomplete inventory")
    return rows


def align_locked(folder, previous, current, delivered, dest, output):
    cards, _ = cr.snapshot(folder)
    old, new = (read_locked(path, cards) for path in (previous, current))
    anchors = cr.baseline(folder, delivered)
    # The same question matcher handles all anchor questions. No judgments,
    # outcomes or information about which questions people rated.
    previous_map = cr.recall.load(previous/"aligned.json")
    aligner.as_card_rows(previous_map, anchors["questions"], old["questions"])
    current_map = aligner.align(anchors, new, dest)
    aligner.as_card_rows(current_map, anchors["questions"], new["questions"])
    cr.write(dest/"matched.json", current_map)
    changes = aligner.align(old, new, dest)
    cr.write(dest/"changes.json", changes)
    claim_rows = compare_claims(old["claims"], new["claims"], dest)
    cr.write(dest/"claim-changes.json", claim_rows)
    delta = aligner.as_card_rows(changes, old["questions"], new["questions"])
    if old != read_locked(previous, cards) or new != read_locked(current, cards):
        raise ValueError("Inventories changed during comparison")
    html = render(dict(model=new["model"], old=old, new=new, four_stage=True,
                       claim_delta=claim_rows, card_delta=delta,
                       evidence=list(cr.context_index(cards).values())))
    output.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with output.open("w", encoding="utf-8-sig") as f:
        output.chmod(0o600)
        f.write(html)
    cr.write(dest/"alignment-lock.json", {str(p.resolve()): cr.recall.sha(p) for p in (
        previous/"aligned.json", previous/"new.json", current/"new.json",
        dest/"matched.json", dest/"changes.json", dest/"claim-changes.json")})


def grade(judgments, previous, current):
    result, seen = [], set()
    for r in judgments:
        n = r["number"]
        old, new = [sol._resolve(rows, n) for rows in (previous, current)]
        if (n in seen or old["number"] != n or new["number"] != n or
                any(_norm(x["question"]) != _norm(r["question"]) for x in (old, new))):
            raise ValueError(f"Nonunique or mismatched anchor {n}")
        seen.add(n)
        decision = r["decision"]
        if decision == "Reword":
            change = "Review"
        else:
            accepted = {"Keep": SAME, "Remove": ABSENT}[decision]
            change = CHANGES[old["status"] in accepted, new["status"] in accepted]
        result.append(dict(number=n, question=r["question"], cohort=r["cohort"],
                           decision=decision, requested=r.get("wording") or "",
                           previous_status=old["status"], previous_text=old["new_text"],
                           new_status=new["status"], new_text=new["new_text"], change=change))
    return result


def score(previous, current, dest, labels):
    locks = cr.recall.load(dest/"alignment-lock.json")
    for p in (previous/"aligned.json", previous/"new.json", current/"new.json",
              dest/"matched.json", dest/"changes.json", dest/"claim-changes.json"):
        if cr.recall.sha(p) != locks[str(p.resolve())]:
            raise ValueError("Changed scoring inputs")
    before = cr.recall.load(previous/"aligned.json")["previous"]
    after = cr.recall.load(dest/"matched.json")["previous"]
    judgments = grade(cr.recall.load(labels), before, after)
    new = cr.recall.load(current/"new.json")
    lookup = {c["id"]: c["label"] for c in new["claims"]}
    cards = [dict(number=n, question=q["question"], reason=q["reason"],
                  claim=" · ".join(lookup[k] for k in q["claim_ids"]), ids=", ".join(q["evidence_ids"]))
             for n, q in enumerate(new["questions"], 1)]
    claims = [dict({k: c[k] for k in ("rank", "label", "kind", "confidence", "score", "source_count",
                                      "event_count", "reason")}, ids=", ".join(c["ids"]))
              for c in new["claims"]]
    changes = cr.recall.load(dest/"changes.json")["previous"]
    cr.write(dest/"report.json", dict(judgments=judgments, cards=cards, claims=claims, changes=changes))
    return {key: dict(Counter(j["change"] for j in judgments if j["decision"] == key))
            for key in ("Keep", "Remove", "Reword")}


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("previous", "current", "dest"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--delivered", type=Path)
    parser.add_argument("--html", type=Path)
    parser.add_argument("--labels", type=Path)
    args = parser.parse_args()
    if args.labels:
        if args.snapshot or args.delivered or args.html:
            parser.error("Match before opening judgments")
        print(score(args.previous, args.current, args.dest, args.labels))
    elif args.snapshot and args.delivered and args.html:
        align_locked(args.snapshot, args.previous, args.current, args.delivered, args.dest, args.html)
    else:
        parser.error("Supply --snapshot, --delivered and --html for matching or --labels for grading")
