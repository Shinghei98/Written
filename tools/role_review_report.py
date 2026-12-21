"""Offline inspection of the two sealed card inventories with original citations."""
from pathlib import Path
import argparse
import os

import compare_roles as comparison
import concept_replay as cr
from conditional_questions import gate_label
from concept_replay_report import render


def with_gates(result):
    positions = {q["id"]: n for n, q in enumerate(result["questions"], 1)}
    return dict(result, questions=[dict(q, gate=gate_label(q, positions)) for q in result["questions"]])


def generate(folder, old, dest, earlier, report, prior, output):
    seal = cr.recall.load(report/"lock.json")
    if seal != {**comparison._inputs(old, dest, earlier, report, prior), **comparison._matches(report)}:
        raise ValueError("Changed profile alignment")
    _, _, before, after = comparison._decks(folder, old, dest, earlier, report, prior)
    cards, _ = cr.snapshot(folder)
    current, previous = after["claims"], before["claims"]
    matched = set()
    rows = []
    statuses = {"Same":"same", "Reworded":"reworded", "Refocused":"refocused","No match":"previous"}
    for entry in cr.recall.load(report/"claim-changes.json"):
        a = previous[entry["number"]-1]
        b = current[entry["target"]-1] if entry["target"] else {}
        if b:
            matched.add(b["id"])
        rows.append(dict(status=statuses[entry["status"]], note=entry["reason"],
                    old_id=a["id"], new_id=b.get("id"), related=[],
                    shared=len(set(a["ids"]) & set(b.get("ids", [])))))
    rows.extend(dict(status="new", old_id=None, new_id=b["id"], shared=0, related=[])
                for b in current if b["id"] not in matched)
    routes = {r["id"]: r for r in cr.recall.load(dest/"verification.json")}
    for c in current:
        c["review"] = c["usefulness"]
        if c["rank"] in routes:
            d = routes[c["rank"]]
            c["route"] = ("Ask. " if d["decision"]=="ask" else "Deferred. ") + d["why"]
    changes = cr.recall.load(report/"changes.json")
    delta = comparison.aligner.as_card_rows(changes, before["questions"], after["questions"])
    html = render(dict(model=after["model"], old=with_gates(before), new=with_gates(after),
                       consolidated=True, roles=True, claim_delta=rows, card_delta=delta,
                       evidence=list(cr.context_index(cards).values())))
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with output.open("w", encoding="utf-8-sig") as f:
        output.chmod(0o600)
        f.write(html)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("folder", "old", "dest", "earlier", "report", "prior", "output"):
        parser.add_argument(key, type=Path)
    generate(**vars(parser.parse_args()))
