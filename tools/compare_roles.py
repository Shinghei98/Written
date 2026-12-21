"""Match frozen role profiles before opening the judgments used to grade them."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import os
from pathlib import Path

import align_concept_cards as aligner
import compare_concise as cc
import compare_four_stage as previous
import concept_replay as cr
from conditional_questions import gate_label
from concise_wording import permitted
from written_ontology.sol_pipeline import _json


def _surface(profile, folder):
    deck = profile["questions"]
    path = folder/"display.json"
    shown = (cr.recall.load(path) if path.exists() else
             {q["id"]: q["question"] for q in deck})
    if (len(shown) != len(deck) or set(shown) != {q["id"] for q in deck}
            or any(not permitted(q["question"], shown[q["id"]], q["category"]) for q in deck)):
        raise ValueError("Different question in display inventory")
    return dict(profile, questions=[dict(q, question=shown[q["id"]]) for q in deck])


def _hashes(paths):
    return {str(path.resolve()): cr.recall.sha(path) for path in paths}


def _inputs(old, dest, earlier, report, prior):
    signed = cr.recall.load(earlier/"lock.json")
    paths = [old/"new.json", prior/"new.json", earlier/"matched.json"]
    if str((earlier/"changes.json").resolve()) in signed:
        paths.append(earlier/"changes.json")
    verified = _hashes(paths)
    if any(signed.get(key) != value for key, value in verified.items()):
        raise ValueError("Earlier match inventory changed")
    remaining = [earlier/"lock.json", dest/"new.json", old/"freeze.json",
                 prior/"freeze.json", dest/"freeze.json"]
    remaining.extend(p/"display.json" for p in (earlier, report) if (p/"display.json").exists())
    return {**verified, **_hashes(remaining)}


def _matches(report):
    return _hashes(report/name for name in ("matched.json", "changes.json", "claim-changes.json"))


def _decks(folder, old, dest, earlier, report, prior):
    cards, _ = cr.snapshot(folder)
    first, raw = cc.loaded(cards, old, prior)
    original, current = cc.loaded(cards, old, dest)
    if first != original:
        raise ValueError("Different original inventories")
    return first, raw, _surface(raw, earlier), _surface(current, report)


def _profile_changes(before, after, report):
    matches = previous.exact_match(before, after)
    descriptions = {
        "same": ("Same", "The same claim remains."),
        "equivalent": ("Reworded", "Different wording for the same claim."),
        "broader": ("Refocused", "Broader subject in the new profile."),
        "narrower": ("Refocused", "More specific subject in the new profile."),
        "relationship": ("Refocused", "Different relationship to the subject."),
        "none": ("No match", "No corresponding claim in the new profile."),
    }
    rows = []
    for n, claim in enumerate(before, 1):
        target, scope = matches[n]
        current = after[target-1] if target else None
        status, reason = descriptions[scope]
        rows.append(dict(number=n, label=claim["label"], status=status, reason=reason,
                         target=current["rank"] if current else None,
                         new_text=current["label"] if current else ""))
    return rows


def align(folder, old, dest, earlier, report, inventory, prior):
    """Match all anchor questions, then the prior cards and claims, without labels."""
    if (report/"lock.json").exists():
        raise ValueError("Use a new directory for a new alignment")
    inputs = _inputs(old, dest, earlier, report, prior)
    _, raw, before, after = _decks(folder, old, dest, earlier, report, prior)
    anchors = cr.baseline(folder, inventory)
    # The earlier lock covers raw wording. Use its decisions unchanged.
    aligner.as_card_rows(cr.recall.load(earlier/"matched.json"), anchors["questions"], raw["questions"])
    matches = {}
    for name, source in (("matched", anchors), ("changes", before)):
        result = aligner.align(source, after, report)
        aligner.as_card_rows(result, source["questions"], after["questions"])
        matches[report/(name + ".json")] = result
    matches[report/"claim-changes.json"] = _profile_changes(before["claims"], after["claims"], report)
    if inputs != _inputs(old, dest, earlier, report, prior):
        raise ValueError("Changed inputs during matching")
    for path, result in matches.items():
        cr.write(path, result)
    signed = {str(path.resolve()): previous.digest(result) for path, result in matches.items()}
    cr.write(report/"lock.json", {**inputs, **signed})


def trace(original, current):
    """Keep every role in a single row, preferring a primary role as the link."""
    links = defaultdict(list)
    for claim in current["claims"]:
        ids = claim["primary"] + claim["detail"]
        if (not claim["primary"] or len(set(ids)) != len(ids) or
                any(type(n) is not int or not 1 <= n <= len(original["claims"]) for n in ids)):
            raise ValueError("Invalid original claim references")
        for n in ids:
            links[n].append((n in claim["detail"], claim["rank"], claim["label"]))
    rows = []
    for n, claim in enumerate(original["claims"], 1):
        roles = sorted(links[n])
        if not roles:
            rank, text = None, ""
            status, reason = "Evidence only", "Retained in the frozen inventory only."
        else:
            detail, rank, text = roles[0]
            if len(roles) > 1:
                status, reason = "Multiple roles", "One source claim contributes to several subjects."
                text = " | ".join(f"{'Detail' if d else 'Primary'} #{i} · {label}"
                                  for d, i, label in roles)
            elif detail:
                status, reason = "Supporting detail", "Kept beneath a broader subject."
            elif current["claims"][rank-1]["primary"][0] == n:
                status, reason = "Retained", "Primary evidence for the consolidated subject."
            else:
                status, reason = "Merged", "Combined with other primary evidence for this subject."
        rows.append(dict(number=n, label=claim["label"], status=status, target=rank,
                         new_text=text, reason=reason))
    return rows


def grade(folder, old, dest, earlier, report, labels, output, prior):
    """Write the workbook data only. The caller owns the separate HTML output."""
    lock = cr.recall.load(report/"lock.json")
    if lock != {**_inputs(old, dest, earlier, report, prior), **_matches(report)}:
        raise ValueError("Inputs changed after matching")
    original, _, before, current = _decks(folder, old, dest, earlier, report, prior)
    deck = current["questions"]
    changes = cr.recall.load(report/"changes.json")
    aligner.as_card_rows(changes, before["questions"], deck)
    prior_map = cc.display_map(cr.recall.load(earlier/"matched.json"), before["questions"],
                               {q["id"]: q["question"] for q in before["questions"]})
    new_map = cr.recall.load(report/"matched.json")["previous"]
    earlier_claims = cr.recall.load(report/"claim-changes.json")
    originals = trace(original, current)
    positions = {q["id"]: n for n, q in enumerate(deck, 1)}
    by_id = {c["id"]: c for c in current["claims"]}
    questions = [dict(number=n, question=q["question"], category=q["category"],
                      gate=gate_label(q, positions),
                      claim=" · ".join(by_id[k]["label"] for k in q["claim_ids"]), reason=q["reason"],
                      ids=", ".join(q["evidence_ids"])) for n, q in enumerate(deck, 1)]
    fields = ("rank", "label", "kind", "confidence", "score", "source_count", "event_count", "reason")
    profile = [dict({k: c[k] for k in fields}, ids=", ".join(c["ids"])) for c in current["claims"]]
    ratings = previous.grade(cr.recall.load(labels), prior_map, new_map)
    cr.write(report/"report.json", dict(judgments=ratings, cards=questions, claims=profile,
                                       changes=changes["previous"], original=originals,
                                       prior_profile=earlier_claims))
    return dict(Counter(r["change"] for r in ratings))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("snapshot", "old", "dest", "earlier", "report", "prior"):
        parser.add_argument(arg, type=Path)
    stage = parser.add_mutually_exclusive_group(required=True)
    stage.add_argument("--inventory", type=Path)
    stage.add_argument("--labels", type=Path)
    parser.add_argument("--html", type=Path, help="Save a private offline comparison after grading")
    args = parser.parse_args()
    work = (args.snapshot, args.old, args.dest, args.earlier, args.report)
    if args.inventory:
        if args.html:
            parser.error("Use --html only when grading")
        if not (args.report/"display.json").exists():
            from concise_wording import display_questions
            display_questions(cr.recall.load(args.dest/"new.json")["questions"], args.report)
        align(*work, args.inventory, args.prior)
    else:
        print(_json(grade(*work, args.labels, args.html, args.prior)))
        if args.html:
            from role_review_report import generate
            generate(*work, args.prior, args.html)
