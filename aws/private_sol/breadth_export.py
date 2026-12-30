"""Rebuild the breadth trial and compare its frozen stages with both prior runs.

Offline only. --partial publishes a separate snapshot of the completed prefix.
Neither the review inputs nor the prior reports can affect the live experiment.
"""
import argparse
from contextlib import redirect_stdout
from html import escape
from math import fsum
import os
from pathlib import Path
from statistics import median
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adaptive_compare as compare
import adaptive_export
import adaptive_run as adaptive
import consolidation_export as shared
import consolidation_run as consolidated
from discovery_export import _verify_spending
from discovery_report import write_private
from compare_run import check, digest, engine, read


def normalize(item, coverage):
    """Expand only the presentation copy, retaining the original metered receipt."""
    import breadth_plan
    stage, receipt, first, settled, wire = item
    decoded = breadth_plan.expand(receipt["result"], first._state.cards)
    view = stage, dict(receipt, result=decoded), first, settled, wire
    return shared.normalize(view, coverage)


def replay(driver, manifest, coverage, partial, normalizer):
    """Verify the complete input, receipts, billing and deck before any comparison."""
    root = driver.DEST
    m = read(root/"input.json")
    stats = read(root/"metrics.json")
    check(m == dict(manifest, selection=driver.POLICY.value) and m["simulation"] is True)
    check(read(root/"coverage.json") == coverage and stats["manifest"] == digest(m))
    check(stats["policy"] == m["selection"] and (partial or stats["finished"]))
    with redirect_stdout(None):
        results = driver.run(m, "replay", partial=partial)
    _verify_spending(results, stats)
    check(results and len(results) <= len(m["stages"]), "No completed stages to export")
    wires = [r[-1] for r in results]
    check(stats["finished"] == (len(wires) == len(m["stages"])))
    if not partial:
        check(read(root/"wire.json") == wires)
        for kind in ("live-receipt", "hold", "usage", "ready"):
            check(len(list(root.glob(kind + "-*.json"))) == len(wires))
    stages = []
    for item, metrics in zip(results, stats["completed"], strict=True):
        source = item[0]["id"]
        row = normalizer(item, coverage[source])
        check(row["source"] == source == m["stages"][len(stages)]["id"])
        check(len(row["claims"]) == metrics["proposals"] and row["retained"] == metrics["claims"])
        check(all(row[k] == metrics[k] for k in ("first_seconds", "ready_seconds",
                                                  "seconds", "validation_seconds", "usage", "cost")))
        check(metrics["votes"] == ["yes"] * compare.branches(row["wire"])["yes"]["nodes"])
        check(all(c["reason"] for c in row["claims"] if c["status"] == "excluded"))
        stages.append(row)
    data = dict(stages=stages, partial=partial)
    if driver is adaptive:
        data["incomplete"] = adaptive_export.interruption(m, results, stats)
        check(data["incomplete"] and data["incomplete"]["source"] == "combined")
    if driver in (adaptive, consolidated):
        prefix = "partial-" if partial else ""
        saved = read(root/(prefix+"report.json"))
        check(not saved.get("recheck") and saved["stages"] == stages)
        check(saved.get("incomplete") == data.get("incomplete"))
        check(read(root/(prefix+"wire.json")) == wires)
    return data, wires


def metered_tail(driver, manifest, current):
    """Account separately for a metered failed attempt, never count a partial deck."""
    i = len(current["stages"])
    root = driver.DEST
    if i >= len(manifest["stages"]) or not (root/f"usage-{i}.json").exists():
        return None
    hold, usage = (read(root/f"{kind}-{i}.json") for kind in ("hold", "usage"))
    source = manifest["stages"][i]["id"]
    check(usage["status"] == "incomplete" and hold["manifest"] == digest(manifest))
    check(usage["stamp"] == hold["stamp"] and usage["source"] == hold["source"] == source)
    check(not (root/f"live-receipt-{i}.json").exists())
    spent = 0.
    for stage in current["stages"]:
        spent += stage["cost"]
    check(hold["spent"] == spent)
    tokens = usage["usage"]
    a, b = tokens["input_tokens"], tokens["output_tokens"]
    check(type(a) is int and a >= 0 and type(b) is int and 0 <= b <= hold["max_output"])
    cost = engine.price(a, b)
    check(cost <= hold["maximum"] and spent + cost <= driver.ceiling(digest(manifest)))
    elapsed = (root/f"usage-{i}.json").stat().st_mtime - (root/f"hold-{i}.json").stat().st_mtime
    check(elapsed >= 0)
    return dict(source=source, name=manifest["stages"][i]["name"], seconds=elapsed,
                status=usage["status"], cost=cost, input_tokens=a, output_tokens=b)


def aggregate(rows, active):
    measures = [compare.measurements(s) for s in rows]
    totals = compare.totals(measures)
    totals.update(proposed=sum(len(s["claims"]) for s in rows),
                  retained=sum(s["retained"] for s in rows),
                  cited=sum(len(set().union(*(compare.citations(c) for c in
                            compare.claims(s)["retained"].values()))) for s in rows),
                  groups=sum(len(s["groups"]) for s in rows) if all("groups" in s for s in rows) else None,
                  median_ready=median(s["ready_seconds"] for s in rows),
                  median_request=median(s["seconds"] for s in rows),
                  median_active=median(s["ready_seconds"] for s in rows
                                       if s["source"] in active) if active else None)
    return totals


def recovered(rows):
    """Recompute fractions only after summing stage-local matched counts."""
    out = {}
    for scope in compare.SCOPES:
        counts = {k: sum(s[scope][k] for s in rows) for k in (
            "previous", "new", "exact", "previous_rows", "new_rows", "shared_rows")}
        for numerator, denominator, key in (("exact", "previous", "recall"),
                                             ("shared_rows", "previous_rows", "evidence_recall")):
            n = counts[denominator]
            counts[key] = counts[numerator] / n if n else None
        out[scope] = counts
    return out


def summarize(runs, pairs):
    """The common source denominator excludes Personality and incomplete attempts."""
    matched = [s["source"] for s in runs["breadth"]["stages"] if s["source"] != "combined"]
    check(matched)
    width = len(matched)
    sources = {k: v["stages"][:width] for k, v in runs.items()}
    check(all([r["source"] for r in rows] == matched for rows in sources.values()))
    active = [source for i, source in enumerate(matched)
              if all(rows[i]["wire"]["root"] for rows in sources.values())]
    recoveries = {}
    for k, pair in pairs.items():
        rows = pair["stages"]
        check([r["source"] for r in rows[:width]] == matched)
        recoveries[k] = dict(sources=recovered(rows[:width]),
                             joint=recovered(rows[width:]) if len(rows) > width else None)
    attempts = {}
    for k, run in runs.items():
        rows = run["stages"]
        failed = run.get("incomplete") or run.get("metered_tail") or {}
        joint = rows[-1] if rows[-1]["source"] == "combined" else None
        attempts[k] = dict(completed=len(rows), partial=not bool(joint), incomplete=failed,
                           cost=fsum(s["cost"] for s in rows) + failed.get("cost", 0),
                           joint=aggregate([joint], []) if joint else None,
                           retained=sum(s["retained"] for s in rows),
                           groups=sum(len(s.get("groups", [])) for s in rows) if k != "adaptive" else None,
                           questions=sum(compare.branches(s["wire"])["distinct_questions"] for s in rows))
    return dict(matched=matched, active=active, recovery=recoveries, attempts=attempts,
                sources={k: aggregate(rows, active) for k, rows in sources.items()})


def clean(value):
    return escape(" ".join(str(value).split()), quote=False).replace("|", "&#124;").replace("[", "&#91;")


def seconds(n):
    return "—" if n is None else f"{n:.1f} s"


def money(n):
    return f"${n:.4f}"


def summary_text(runs, stats):
    keys = ("adaptive", "consolidated", "breadth")
    lines = ["# Private interview comparison", "",
             "Adaptive is the earlier run with an unfinished Personality request. Consolidated "
             "is the last completed run. Breadth is the new trial. All use the same screened "
             "observations. Each run carries its own simulated Yes history. Fitness stays separate.",
             ""]
    if stats["attempts"]["breadth"]["partial"]:
        lines += ["**Partial results.** Only completed decks are playable. The new spend covers "
                  "completed calls and any metered incomplete attempt. Unsettled requests are excluded.", ""]
        failed = stats["attempts"]["breadth"]["incomplete"]
        if failed:
            lines += [f'**{clean(failed["name"])} remained incomplete.** The attempt cost an estimated '
                      f'{money(failed["cost"])}. No part of that stage enters the paired results.', ""]
    prefix = "partial-" if runs["breadth"]["partial"] else ""
    lines += [f"[All claims and evidence]({prefix}Consolidated.html) · "
              f"[Interview player]({prefix}Play.html) · [All answer effects]({prefix}Branches.md) · "
              f"[Claim inventory]({prefix}Claims.csv)", "",
              f"[Compare with Adaptive]({prefix}adaptive/Comparison.html) · "
              f"[Compare with Consolidated]({prefix}consolidated/Comparison.html)", ""]
    lines += [f'## Matched connections · {len(stats["matched"])}', "",
              "| Measure | Adaptive | Consolidated | Breadth |", "|---|---:|---:|---:|"]

    def row(title, values):
        lines.append("| " + title + " | " + " | ".join(map(str, values)) + " |")

    metrics = stats["sources"]
    for field, label, fmt in (
        ("proposed", "Proposals", str), ("retained", "Retained claims", str),
        ("cited", "Distinct evidence rows cited by retained claims", str),
        ("distinct_questions", "Distinct questions", str), ("abstentions", "Empty decks", str),
        ("paths", "Answer paths", str), ("median_ready", "Median deck ready", seconds),
        ("median_active", f'Median ready with cards in all three runs ({len(stats["active"])})', seconds),
        ("median_request", "Median full response", seconds), ("seconds", "Sum of request times", seconds),
        ("cost", "Estimated Sol spend", money)):
        row(label, [fmt(metrics[k][field]) for k in keys])
    routes = [metrics[k]["reachable"] for k in keys]
    row("Yes and No lead to different questions", [r["different"]-r["one_ends"] for r in routes])
    row("Only one of Yes and No ends the stage", [r["one_ends"] for r in routes])
    row("Cards where Yes or No continues", [r["eligible"] for r in routes])
    lines += ["", "The all-source median includes decisions to ask nothing. Ready means that the "
              "local runner installed a complete validated deck. The rest of the response still has "
              "to finish before the next request. These are provider and local timings. Phone "
              "networking, rendering and any animation are outside this measurement.", "",
              "## Claim recovery", "",
              "| Reference | Exact retained | Matching cited rows | Exact proposals |",
              "|---|---:|---:|---:|"]
    for key in keys[:2]:
        for section, rec in stats["recovery"][key].items():
            if rec:
                r, p = rec["retained"], rec["proposed"]
                row(key.title() + (" · Personality" if section == "joint" else " · sources"),
                    [compare.ratio(r["exact"], r["previous"]),
                     compare.ratio(r["shared_rows"], r["previous_rows"]),
                     compare.ratio(p["exact"], p["previous"])])
    lines += ["", "Exact recovery pairs the same normalized subject and relation once within "
              "a stage. Shared evidence counts matching observed rows, including counterevidence. "
              "Renamed findings can escape this metric. Matching a citation does not establish the "
              "same meaning. These comparisons cannot establish truth or personal usefulness.", "",
              "## Source details", "",
              "Each cell follows the order Adaptive → Consolidated → Breadth.", "",
              "| Source | Retained | Ready | Full response | Estimated cost |",
              "|---|---|---|---|---|"]
    for i in range(len(stats["matched"])):
        rows = [runs[k]["stages"][i] for k in keys]
        row(clean(rows[-1]["name"]), [" → ".join(fmt(r[field]) for r in rows)
                                     for field, fmt in (("retained", str), ("ready_seconds", seconds),
                                                        ("seconds", seconds), ("cost", money))])
    lines += ["", "## Personality and total usage", "",
              "| Trial | Joint result | Joint ready | Full joint request | Joint cost | Total spend |",
              "|---|---|---:|---:|---:|---:|"]
    for k in keys:
        run = stats["attempts"][k]
        joint, failed = run["joint"], run["incomplete"]
        if joint:
            cells = [f'{joint["retained"]} retained', seconds(joint["ready_seconds"]),
                     seconds(joint["seconds"]), money(joint["cost"])]
        elif failed.get("source") == "combined":
            cells = ["Incomplete", "—", seconds(failed.get("seconds")), money(failed["cost"])]
        else:
            cells = ["Pending", "—", "—", "—"]
        row(k.title(), [*cells, money(run["cost"])])
    lines += ["", "Incomplete request durations are estimated from reservation to "
              "final status. Total estimates include metered failures. They exclude prior photo analysis, "
              "hosting and later profile processing.", "",
              "## New interview", ""]
    latest = stats["attempts"]["breadth"]
    lines += [f'{latest["completed"]} completed stages · {latest["retained"]} retained claims · '
              f'{latest["groups"]} groups · {latest["questions"]} distinct questions', "",
              "Groups overlap individual claims and can include conditional propositions. Only "
              "the Yes path reaches the next connection in this simulation. The other choices "
              "are real local paths in that stage. None is a personal confirmation.", ""]
    for stage in runs["breadth"]["stages"]:
        nodes = {n["id"]: n for n in stage["wire"]["nodes"]}
        root = stage["wire"]["root"]
        lines += ["### " + clean(stage["name"]), "",
                  f'Groups · {len(stage["groups"])}  /  Retained · {stage["retained"]}  /  '
                  f'Paths · {compare.branches(stage["wire"])["paths"]}', ""]
        if not root:
            lines += ["No playable question.", ""]
            continue
        lines += ["**" + clean(nodes[root]["question"]) + "**", ""]
        for choice in compare.CHOICES:
            nxt = nodes[root]["next"][choice]
            lines.append(f'- {choice.title()} → ' + (clean(nodes[nxt]["question"]) if nxt else "End"))
        lines.append("")
    return "\n".join(lines)


def publish(driver, runs):
    data = runs["breadth"]
    prefix = "partial-" if data["partial"] else ""
    root = driver.DEST
    check(root.resolve() == root and not root.stat().st_mode & 0o077)
    pairs = {key: shared.paired(f"the {key} trial", runs[key], data, root/(prefix+key),
                                current="breadth", baseline=key)
             for key in ("adaptive", "consolidated")}
    stats = summarize(runs, pairs)
    shared.write_reports(root, prefix, data)
    write_private(root/(prefix+"Summary.md"), summary_text(runs, stats))
    driver.put(prefix+"summary.json", stats, True)
    driver.put(prefix+"report.json", data, True)
    return stats["attempts"]["breadth"]


def export(partial=False):
    import breadth_run as driver
    manifest = read(driver.DEST/"input.json")
    coverage = read(driver.DEST/"coverage.json")
    check(manifest["selection"] == driver.POLICY.value)
    fresh, wires = replay(driver, manifest, coverage, partial, normalize)
    if partial:
        tail = metered_tail(driver, manifest, fresh)
        if tail:
            # A streamed plan can precede a truncated inventory. Do not show the
            # standard pre-plan failure notice or offer an unsettled deck.
            fresh["metered_tail"] = tail
        driver.put("partial-wire.json", wires, True)
    older, _ = replay(adaptive, manifest, coverage, True, adaptive_export.normalized)
    previous, _ = replay(consolidated, manifest, coverage, False, shared.normalize)
    return publish(driver, dict(adaptive=older, consolidated=previous, breadth=fresh))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial", action="store_true")
    os.umask(0o077)
    with patch("socket.socket.connect", side_effect=AssertionError("No network in replay")):
        result = export(parser.parse_args().partial)
        print({k: result[k] for k in ("completed", "retained", "groups", "questions", "cost")})
