"""Audit two saved offline claim-region results that cover the same frozen evidence."""
import argparse
from collections import Counter
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def index(rows, key):
    result = {key(row): row for row in rows}
    if len(rows) != len(result):
        raise ValueError("Duplicate identities in replay")
    return result


def evidence(result):
    fields = ("id", "stable_id", "source", "action", "date", "event", "context")
    return index([{f: r.get(f) for f in fields} for r in result["report"]["observations"]],
                 lambda r: r["id"])


def scope(claim):
    return (claim["type"], claim["relationship"], claim.get("action", ""),
            claim.get("status", "unknown"), claim.get("qualifier", ""))


def audit(before, after):
    records = evidence(before)
    if records != evidence(after):
        raise ValueError("Different frozen evidence")
    for result in (before, after):
        verified = result["verification"]
        if (verified["model_calls"] != 0 or not verified["predictions_byte_identical"] or
                not verified["saved_response_files_byte_identical"] or not verified["prediction_sha256"]):
            raise ValueError("Expected authenticated model-call-free replay")
    if before["verification"]["prediction_sha256"] != after["verification"]["prediction_sha256"]:
        raise ValueError("Different frozen predictions")
    if ({k: v for k, v in before["cutoffs"].items() if k != "version"} !=
            {k: v for k, v in after["cutoffs"].items() if k != "version"}):
        raise ValueError("Compare runs using the same decision boundaries and calibration")
    old = index(before["assessments"], lambda a: a["proposition"]["key"])
    current = index(after["assessments"], lambda a: a["proposition"]["key"])
    assigned, groups = set(), []
    for key, item in current.items():
        claim = item["proposition"]
        members = claim.get("merge_members", [key])
        if (not members or len(set(members)) != len(members) or assigned.intersection(members)
                or not set(members) <= old.keys()):
            raise ValueError("Each original proposition must map to exactly one merged proposition")
        assigned.update(members)
        parts = [old[k] for k in members]
        citations, source_claims = set(), set()
        for part in parts:
            prior = part["proposition"]
            if scope(prior) != scope(claim):
                raise ValueError("Merge changed the proposition's scope")
            citations.update(prior["ids"])
            source_claims.update(prior["claim_ids"])
        if (citations != set(claim["ids"]) or len(claim["ids"]) != len(citations)
                or not citations <= records.keys() or source_claims != set(claim["claim_ids"])):
            raise ValueError("Merge lost, duplicated, or added citations or source claims")
        groups.append((item, parts))
    if assigned != old.keys():
        raise ValueError("Unaccounted original propositions")
    return records, groups


def cell(text):
    return " ".join(escape(str(text)).splitlines()).replace("|", "&#124;").replace("`", "&#96;")


def grade(reading):
    n = reading["score"]
    return reading["confidence"] if n is None else f'{reading["confidence"]} ({n}/4)'


def counts(result):
    count = Counter(a["pooled"]["decision"] for a in result["assessments"])
    return ", ".join(f"{count[k]} {k}" for k in ("infer", "ask", "suppress"))


def assessment_line(item):
    c, r = item["proposition"], item["pooled"]
    rel = c["action"] or c["relationship"]
    ind = r["independent_events"]
    return (f'{cell(c["term"])} · {cell(rel)} · {cell(", ".join(c["claim_ids"]))} | '
            f'{grade(r)} | {r["decision"]} | {r["positive_episode_groups"]} | '
            f'{ind if ind is not None else "unknown"} | {cell(", ".join(c["ids"]))}')


def render(before, after, fingerprints=None):
    records, groups = audit(before, after)
    added = [(a, parts) for a, parts in groups if len(parts) > 1]
    pooled_before = [(a, prior) for a, parts in groups for prior in parts
                     if len(prior["proposition"]["claim_ids"]) > 1]
    changed = [(a, parts[0]) for a, parts in groups if len(parts) == 1 and any(
        a["pooled"][k] != parts[0]["pooled"][k] for k in ("score", "decision"))]
    lines = ["# Written claim merge replay", "",
             f'{len(records)} frozen observations, {len(before["assessments"])} baseline propositions and '
             f'{len(groups)} resulting propositions. Both runs used the same saved Sol replies.',
             "", f'Baseline decisions were {counts(before)}. After merging they were {counts(after)}.',
             "", "Support grades run from 0 to 4. An ungraded claim lacks a matching saved reading. "
             "A group of cited records can describe one order or outing. Unknown independence stays unknown. "
             "An eligible claim remains in Ask at cold start.", "", "## Newly merged propositions", ""]
    header = ["| Stage and claim | Strength | Decision | Positive episode groups | Independent episodes credited | Cited IDs |",
              "|---|---|---|---:|---|---|"]
    if not added:
        lines.extend(["No previously separate propositions merged.", ""])
    for item, parts in added:
        c, r = item["proposition"], item["pooled"]
        lines.extend([f'### {cell(c["term"])} · {cell(c["action"] or c["relationship"])}', ""])
        reasons = c.get("merge_reasons", [])
        for reason in reasons:
            if str(reason).startswith("reviewed_alias "):
                lines.extend(["The saved review linked the two names to the same subject and relationship.", "",
                              f'Review request and response fingerprints · `{cell(reason.split(" ", 1)[1])}`', ""])
            else:
                lines.extend([cell(reason.replace("_", " ")), ""])
        lines.extend(header)
        for p in parts:
            lines.append("| Before · " + assessment_line(p) + " |")
        lines.extend(["| Pooled · " + assessment_line(item) + " |", ""])
        known = [p["pooled"]["score"] for p in parts if p["pooled"]["score"] is not None]
        if known and r["score"] is not None:
            lines.extend([f'The score changed by {r["score"] - max(known):+d} from the strongest graded member '
                          'on the four-point support scale.', ""])
        else:
            lines.extend(["A numeric change cannot be calculated from the available grades.", ""])
        lines.extend(["| Citation | Source and action | Date | Frozen episode | Pooled evidence role |",
                      "|---|---|---|---|---|"])
        for key in c["ids"]:
            rec = records[key]
            values = [key, rec["source"] + " · " + rec["action"], rec["date"] or "unknown",
                      rec["event"] or "unknown", r["roles"].get(key, "ungraded")]
            lines.append("| " + " | ".join(map(cell, values)) + " |")
        lines.append("")
    lines.extend(["## Already grouped in the baseline", "",
                  "These original propositions already used multiple frozen claim IDs. The single-observation "
                  "grades below show what each citation contributed before the new merge experiment.", ""])
    if pooled_before:
        lines.extend(["| Original proposition and claim IDs | Single-observation support | Previously pooled | Current pooled |",
                      "|---|---|---|---|"])
    for item, prior in pooled_before:
        c = prior["proposition"]
        local = ", ".join(f'{key} · {grade(x)}' for key,x in prior["per_observation"].items())
        fields = [c["term"] + " · " + (c["action"] or c["relationship"]) + " · " + ", ".join(c["claim_ids"]),
                  local, grade(prior["pooled"]) + " · " + prior["pooled"]["decision"],
                  grade(item["pooled"]) + " · " + item["pooled"]["decision"]]
        lines.append("| " + " | ".join(map(cell, fields)) + " |")
    if not pooled_before:
        lines.append("No original proposition used multiple frozen claim IDs.")
    lines.extend(["", "## Changes outside new merges", ""])
    if changed:
        lines.extend(header)
        for item, previous in changed:
            lines.extend(["| Before · " + assessment_line(previous) + " |", "| After · " + assessment_line(item) + " |"])
    else:
        lines.append("All propositions outside the new merges retained their original support grade and decision.")
    if fingerprints:
        lines.extend(["", "## Replay fingerprints", ""] + [f'- {k} · `{v}`' for k,v in fingerprints.items()])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("baseline", "merged", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if args.output.resolve() in {args.baseline.resolve(), args.merged.resolve()}:
        parser.error("Use a separate Markdown path for the report")
    old, new = args.baseline.read_bytes(), args.merged.read_bytes()
    fingerprints = {k: sha256(v).hexdigest() for k,v in (("Baseline", old),("Merged", new))}
    report = render(json.loads(old), json.loads(new), fingerprints)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(report)
            tmp.flush()
            os.replace(path, args.output)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
