"""Compare two normalized discovery exports locally. No provider dependencies.

python3.12 -IB aws/private_sol/adaptive_compare.py PREVIOUS.json NEW.json OUTPUT_DIR
For a frozen validation replay use --baseline recheck-v2 and a separate folder.
For a completed prefix use --partial STATUS.json with the next incomplete request.
"""
import argparse
import csv
from difflib import SequenceMatcher
from functools import lru_cache
from html import escape
from io import StringIO
import json
from math import fsum, isfinite
import os
from pathlib import Path
import re
from statistics import median
from tempfile import mkstemp
from unicodedata import normalize


CHOICES = ("yes", "no", "skip", "favourite")
SCOPES = ("retained", "proposed")
RUNS = ("previous", "new")
BASELINES = ("live-v1", "recheck-v2")


def check(condition):
    if not condition:
        raise ValueError("Inconsistent discovery reports")


def norm(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def branches(wire):
    """Shared nodes count once, even when many histories reach the same node."""
    nodes = {row["id"]: row for row in wire["nodes"]}
    check(len(nodes) == len(wire["nodes"]) and all(type(n) is int and n > 0 for n in nodes))
    questions = {n: norm(row["question"]) for n, row in nodes.items()}
    seen = set()

    @lru_cache(None)
    def visit(n):
        check(type(n) is int)
        if n == 0:
            return 1
        check(n in nodes and n not in seen and questions[n])
        seen.add(n)
        edges = nodes[n]["next"]
        check(set(edges) == set(CHOICES) and all(type(x) is int for x in edges.values()))
        return sum(visit(edges[a]) for a in CHOICES)

    start = wire["root"]
    check(type(start) is int)
    paths = visit(start) if start else 0
    check(seen == nodes.keys())
    yes = []
    while start:
        yes.append(start)
        start = nodes[start]["next"]["yes"]

    def count(keys):
        eligible = different = endings = same_wording = 0
        for n in keys:
            edges = nodes[n]["next"]
            a, b = edges["yes"], edges["no"]
            eligible += bool(a or b)
            if questions.get(a) != questions.get(b):
                different += 1
                endings += not (a and b)
            elif a != b:
                same_wording += 1
        return dict(nodes=len(keys), eligible=eligible, different=different,
                    one_ends=endings, same_wording=same_wording)

    return dict(yes=count(yes), reachable=count(nodes), paths=paths,
                distinct_questions=len(set(questions.values())), abstentions=int(not nodes))


def nonnegative(value):
    check(type(value) in (int, float) and isfinite(value) and value >= 0)
    return value


def measurements(stage):
    values = dict(seconds=stage["seconds"], cost=stage["cost"],
                  ready_seconds=stage.get("ready_seconds"), first_seconds=stage.get("first_seconds"))
    for key, value in values.items():
        if key in ("ready_seconds", "first_seconds") and value is None:
            continue
        nonnegative(value)
    return {**values, **branches(stage["wire"])}


def claims(stage):
    rows = stage["claims"]
    full = {c["id"]: c for c in rows}
    check(len(full) == len(rows) and all(type(k) is int for k in full))
    retained = {k: c for k, c in full.items() if c["status"] not in ("excluded", "conditional")}
    check(len(retained) == stage["retained"])
    return dict(proposed=full, retained=retained)


def citations(claim):
    # Exported observations are local to a stage. Row numbers alone may be reused
    # for other records. Ignore answer history and unresolved references.
    result = set()
    for line in claim["support"] + claim["against"]:
        match = re.fullmatch(r"Row (\d+) · (.+)", line, re.DOTALL)
        if match:
            result.add((int(match[1]), norm(match[2])))
    return result


def recovery(previous, new):
    """Reserve exact matches first. Rank review suggestions without counting them."""
    def index(rows):
        return {k: (norm(c["subject"]), norm(c["relation"]), citations(c)) for k, c in rows.items()}

    old, fresh = index(previous), index(new)
    pairs = []
    left, right = set(old), set(fresh)

    def pair(edges):
        for _, i, j, reason in sorted(edges):
            if i in left and j in right:
                left.remove(i)
                right.remove(j)
                pairs.append(dict(previous=i, new=j, basis=reason, shared=len(old[i][2] & fresh[j][2])))

    pair((-len(rows & evidence), i, j, "exact")
         for i, (subject, relation, rows) in old.items()
         for j, (other, kind, evidence) in fresh.items()
         if subject and relation and (subject, relation) == (other, kind))
    exact = len(pairs)
    candidates = []
    for i in sorted(left):
        subject, relation, rows = old[i]
        for j in sorted(right):
            other, kind, evidence = fresh[j]
            if not subject or not other or not relation or relation != kind:
                continue
            overlap = len(rows & evidence)
            similar = SequenceMatcher(None, subject, other, autojunk=False).ratio()
            near = min(len(subject), len(other)) >= 5 and similar >= .85
            if overlap or near:
                basis = "both" if overlap and near else "citation" if overlap else "wording"
                candidates.append(((-int(near), -overlap, -similar), i, j, basis))
    pair(candidates)
    a = set().union(*(row[2] for row in old.values()))
    b = set().union(*(row[2] for row in fresh.values()))
    counts = dict(previous=len(old), new=len(fresh), exact=exact, possible=len(pairs)-exact,
                  unmatched_previous=len(left), unmatched_new=len(right),
                  previous_rows=len(a), new_rows=len(b), shared_rows=len(a & b))
    detail = dict(pairs=pairs, previous_only=sorted(left), new_only=sorted(right))
    return counts, detail


def totals(rows):
    result = {}
    for key, sample in rows[0].items():
        values = [row[key] for row in rows]
        if isinstance(sample, dict):
            result[key] = totals(values)
        elif None in values:
            result[key] = None
        elif key == "cost":
            result[key] = round(fsum(values), 10)
        elif key.endswith("seconds"):
            result[key] = fsum(values)
        else:
            result[key] = sum(values)
    return result


def partial_usage(previous, completed, status):
    """Keep failed request usage out of every completed-stage measurement."""
    check(isinstance(status, dict) and 0 < len(completed) < len(previous))
    pending = previous[len(completed):]
    next_stage = pending[0]
    check(all(isinstance(s["source"], str) and s["source"].strip() for s in previous))
    check(status.get("status") == "incomplete" and status.get("source") == next_stage["source"])
    for k in ("input_tokens", "output_tokens"):
        check(type(status.get(k)) is int and status[k] >= 0)
    for k in ("seconds", "cost"):
        nonnegative(status.get(k))
    failed = {k: status[k] for k in ("source", "status", "cost", "seconds", "input_tokens", "output_tokens")}
    failed["name"] = next_stage["name"]
    failed["elapsed_basis"] = "Estimate from hold to status"

    def usage(rows):
        return dict(cost=round(fsum(nonnegative(r["cost"]) for r in rows), 10),
                    seconds=fsum(nonnegative(r["seconds"]) for r in rows))

    attempted = usage([*completed, failed])
    return dict(paired_stages=len(completed), unpaired_sources=[s["source"] for s in pending],
                incomplete=failed, previous_full=usage(previous),
                new_including_incomplete=dict(cost=attempted["cost"], estimated_seconds=attempted["seconds"]))


def compare(previous, new, baseline="live-v1", *, partial=None):
    """Return JSON-safe stage metrics and pairs of local claim IDs, without evidence text."""
    check(baseline in BASELINES and previous.get("recheck", False) == (baseline == "recheck-v2"))
    check(not new.get("recheck"))
    sources = [s["source"] for s in previous["stages"]]
    check(sources and len(set(sources)) == len(sources))
    completed = [s["source"] for s in new["stages"]]
    if partial is None:
        check(sources == completed)
    else:
        check(sources[:len(completed)] == completed)
        usage = partial_usage(previous["stages"], new["stages"], partial)
    stages = []
    for a, b in zip(previous["stages"], new["stages"]):
        stage = dict(source=a["source"], name=b["name"], previous=measurements(a),
                     new=measurements(b), details={})
        old, fresh = claims(a), claims(b)
        for scope in SCOPES:
            stage[scope], stage["details"][scope] = recovery(old[scope], fresh[scope])
        stages.append(stage)
    summary = totals([{k: s[k] for k in RUNS + SCOPES} for s in stages])
    for run in RUNS:
        for clock in ("seconds", "ready_seconds", "first_seconds"):
            times = [s[run][clock] for s in stages if s["source"] != "combined"]
            summary[run]["median_source_" + clock] = median(times) if times and None not in times else None
    for stage in [*stages, summary]:
        for scope in SCOPES:
            counts = stage[scope]
            counts["recall"] = counts["exact"] / counts["previous"] if counts["previous"] else None
            counts["evidence_recall"] = (counts["shared_rows"] / counts["previous_rows"]
                                         if counts["previous_rows"] else None)
    data = dict(baseline=baseline, totals=summary, stages=stages)
    if partial is not None:
        data["partial"] = usage
    return data


def spreadsheet(data):
    def flatten(obj, prefix=""):
        for k, v in obj.items():
            if isinstance(v, dict):
                yield from flatten(v, prefix+k+"_")
            else:
                yield prefix+k, v

    def cell(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    out = StringIO(newline="")
    writer = csv.writer(out)
    extra = dict(flatten(data.get("partial", {})))
    if extra:
        extra["unpaired_sources"] = ", ".join(extra["unpaired_sources"])
    writer.writerow(["baseline", "source", "name"] + [k for k, _ in flatten(data["totals"])] + list(extra))
    for row in [*data["stages"], data["totals"]]:
        values = dict(flatten({k: row[k] for k in RUNS + SCOPES}))
        title = "Paired stages only" if extra else "Total"
        writer.writerow([data["baseline"], cell(row.get("source", "")), cell(row.get("name", title))]
                        + [values.get(k) for k, _ in flatten(data["totals"])]
                        + [cell(v) if row is data["totals"] else None for v in extra.values()])
    return "\ufeff" + out.getvalue()


def ratio(count, total):
    return f"{count:,} / {total:,} ({count / total:.1%})" if total else "—"


def clock(seconds):
    return "—" if seconds is None else f"{seconds:,.2f} s"


def recovery_table(stage):
    def row(label, values):
        return f"<tr><th scope='row'>{label}</th>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"

    def values(k):
        return [stage[scope][k] for scope in SCOPES]

    return "".join([
        "<table><caption>Claim recovery</caption><thead><tr><td></td><th>Retained</th>",
        "<th>All proposals</th></tr></thead><tbody>",
        row("Previous count", values("previous")), row("New count", values("new")),
        row("Exact matches", values("exact")), row("Possible renames", values("possible")),
        row("Previous without a pair", values("unmatched_previous")),
        row("New without a pair", values("unmatched_new")),
        row("Cited rows recovered", [ratio(stage[s]["shared_rows"], stage[s]["previous_rows"])
                                    for s in SCOPES]),
        row("New run’s cited rows", values("new_rows")), "</tbody></table>"])


def run_table(stage):
    def row(label, value):
        cells = "".join(f"<td>{value(stage[k])}</td>" for k in RUNS)
        return f"<tr><th scope='row'>{label}</th>{cells}</tr>"

    parts = ["<table><caption>Interview and timing</caption><thead><tr><td></td>",
             "<th>Previous</th><th>New</th></tr></thead><tbody>"]
    for key, title in (("yes", "Yes path"), ("reachable", "All reachable")):
        parts.append(f'<tr><th class="group" colspan="3">{title}</th></tr>')
        for label, metric in (("Nodes", "nodes"), ("Eligible", "eligible"),
                              ("Changed next step", "different"), ("One answer ends", "one_ends"),
                              ("Same wording, different node", "same_wording")):
            parts.append(row(label, lambda r: r[key][metric]))
        parts.append(row("Changed / eligible", lambda r: ratio(r[key]["different"], r[key]["eligible"])))
        parts.append(row("Changed / all", lambda r: ratio(r[key]["different"], r[key]["nodes"])))
    parts += [row("Distinct questions", lambda r: r["distinct_questions"]),
              row("Answer paths", lambda r: f'{r["paths"]:,}'),
              row("Empty decks", lambda r: r["abstentions"]),
              '<tr><th class="group" colspan="3">Measurement</th></tr>',
              row("Request", lambda r: clock(r["seconds"])),
              row("First text", lambda r: clock(r["first_seconds"])),
              row("Deck ready", lambda r: clock(r["ready_seconds"])),
              row("Estimated cost", lambda r: f'${r["cost"]:.6f}')]
    if "source" not in stage:
        parts += [row("Median source request", lambda r: clock(r["median_source_seconds"])),
                  row("Median source first text", lambda r: clock(r["median_source_first_seconds"])),
                  row("Median source ready", lambda r: clock(r["median_source_ready_seconds"]))]
    return "".join(parts) + "</tbody></table>"


def claim_lists(details, a, b):
    def label(rows, key):
        c = rows[key]
        return (f'<bdi>#{key} {escape(c["subject"])}</bdi> '
                f'<small>{escape(c["relation"])} · {escape(c["status"])}</small>')

    def group(title, items):
        if not items:
            return ""
        return (f'<details><summary>{title} ({len(items)})</summary><ul>'
                + "".join(f"<li>{item}</li>" for item in items) + "</ul></details>")

    exact, possible = [], []
    for pair in details["pairs"]:
        basis = pair["basis"]
        title = {"citation": "Shared citation", "wording": "Similar wording",
                 "both": "Similar wording and shared citation", "exact": "Exact"}[basis]
        item = (f'<div>{label(a, pair["previous"])}</div><div>{label(b, pair["new"])}</div>'
                f'<small>{title} · Shared rows {pair["shared"]}</small>')
        (exact if basis == "exact" else possible).append(item)
    return (group("Possible renames for review", possible)
            + group("Previous without a pair", [label(a, i) for i in details["previous_only"]])
            + group("New without a pair", [label(b, j) for j in details["new_only"]])
            + group("Exact matches", exact))


def recovery_line(stage):
    parts = []
    for key, title in zip(SCOPES, ("Retained", "All proposals")):
        c = stage[key]
        fraction = ratio(c["exact"], c["previous"])
        meter = (f'<meter aria-label="{title}" value="{c["exact"]}" max="{c["previous"]}"></meter>'
                 if c["previous"] else "<span></span>")
        parts.append(f'<div class="bar"><span>{title}</span>{meter}<strong>{fraction}</strong></div>')
    return "".join(parts)


def partial_notice(usage):
    failed = usage["incomplete"]
    before, after = usage["previous_full"], usage["new_including_incomplete"]
    excluded = ", ".join(escape(s) for s in usage["unpaired_sources"])
    return f"""<aside>
<h2>Partial comparison</h2>
<p><strong>{escape(failed["name"])} was incomplete.</strong> Both runs completed
{usage["paired_stages"]} matching {"stage" if usage["paired_stages"] == 1 else "stages"}.
Claim counts, branch comparisons and paired totals exclude {excluded} from both runs.</p>
<h3>Usage including the incomplete request</h3>
<p>The full previous run cost an estimated ${before["cost"]:.6f} over {clock(before["seconds"])}
of requests. The new attempt cost an estimated ${after["cost"]:.6f} over about
{clock(after["estimated_seconds"])}. These figures cannot establish a full-run speed improvement.</p>
<p>The incomplete request used {failed["input_tokens"]:,} input and {failed["output_tokens"]:,}
output tokens, costing an estimated ${failed["cost"]:.6f}. Its {clock(failed["seconds"])}
is an elapsed estimate from hold to status. The new attempt adds that estimate to
completed request times.</p></aside>"""


def render(data, previous, new):
    t = data["totals"]
    partial = data.get("partial")
    label = ("The baseline is the original live v1 run." if data["baseline"] == "live-v1" else
             "The baseline is the offline v2 recheck of the original responses. "
             "Its costs and timings come from the initial calls. Later prompts kept their original history.")
    parts = ["""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">
<meta name="format-detection" content="telephone=no,email=no,address=no">
<title>Written · Private comparison</title><style>""", CSS, """</style></head>
<body><header id="top"><div class="mast"><b>Written</b><span>Private comparison</span></div>
<h1>Which claims returned?</h1>""",
             partial_notice(partial) if partial else "",
             "<p>Each line shows how many previous claims have an exact match in the new run.</p>",
             recovery_line(t), f"<p>{label} Both runs followed simulated Yes answers. "
             "No answer here verifies a personal fact.</p></header>",
             '<div class="page"><nav aria-label="Stages"><a href="#top">Overview</a>']
    for i, s in enumerate(data["stages"]):
        parts.append(f'<a href="#stage{i}">{escape(s["name"])}</a>')
    parts.extend(["""</nav><main>
<details class="guide"><summary>How to read the comparison</summary>
<p>All proposals include conditional and excluded claims. Retained claims omit both after the
simulated Yes path. Matching starts over for each stage and each column. Totals count a
subject again if it appears in another stage. Health only matches within Health.</p>
<p>Exact matches require the same subject and relation after Unicode normalization, case folding
and whitespace cleanup. Each proposal can pair once. For duplicates, pairs sharing more cited rows
take priority. Equal labels can still hide different interpretations.</p>
<p>Possible renames share a relation and either a cited row or at least 85% character sequence
similarity for subjects of five or more characters. Closely worded pairs get first choice, then
those with more shared citations. These suggestions can miss alternatives or link unrelated
claims. They never increase exact recovery.</p>
<p>Cited rows count distinct observation numbers with matching normalized descriptions in the same
stage, across support and counterevidence. A row can return under a different claim or change sides.
Unresolved references and earlier answers are omitted. Renumbered evidence may be missed.</p>
<p>A node is eligible if Yes or No continues. A changed step means the next questions differ
after normalization or only one answer ends the stage. Different nodes with the same next
wording count separately. Routing alone cannot show how an answer changes other claims.</p>
<p>All reachable counts a shared node once, including branches reached through Skip or Favourite.
Distinct questions merge repeated wording within a stage. An empty deck has zero answer paths.</p>
<p>Times are seconds. Request measures the full model response. First text measures the wait
for the first nonempty text received from the stream. Deck ready includes the full plan,
validation, compilation and local installation. Totals add stage times.
Medians omit the final joint review. A dash means either a missing
measurement or an empty denominator. Sol estimates are in US dollars and omit hosting and
earlier photo work. This report does not measure phone latency.</p></details>""",
                  "<h2>Paired stages only</h2>" if partial else "<h2>Across all stages</h2>",
                  '<div class="tables">', recovery_table(t), run_table(t), "</div>"])
    for i, (s, a, b) in enumerate(zip(data["stages"], previous["stages"], new["stages"])):
        parts.append(f'<section id="stage{i}"><h2>{escape(s["name"])}</h2>')
        if s["source"] == "health":
            parts.append("<p>This review stays separate from the other stages.</p>")
        parts.extend([recovery_line(s), '<details><summary>Counts, branches and timing</summary>',
                      '<div class="tables">', recovery_table(s), run_table(s), "</div></details>"])
        old, fresh = claims(a), claims(b)
        if old["proposed"] or fresh["proposed"]:
            parts.append("<p>Pairs show the previous claim first, then the new claim. "
                         "Numbers refer to each run’s own Discovery report.</p>")
            for scope, title in zip(SCOPES, ("Retained claims", "All proposals")):
                lists = claim_lists(s["details"][scope], old[scope], fresh[scope])
                if lists:
                    parts.extend([f'<h3>{title}</h3>', lists])
        else:
            parts.append("<p>Neither run proposed a claim here.</p>")
        parts.append('<a class="back" href="#top">Back to overview</a></section>')
    parts.append("</main></div></body></html>")
    return "".join(parts)


CSS = """
:root {--ink:#172c45;--blue:#334ea6;--sea:#007064;--wash:#e6ecf6;--slate:#475c75;
  background:#fbfcff;color:var(--ink);font:1rem/1.52 "Avenir Next",system-ui,sans-serif}
* {box-sizing:border-box;min-width:0}
body {margin:0 auto;max-width:1240px;padding:0 clamp(14px,4vw,48px);overflow-wrap:anywhere;
  font-variant-numeric:tabular-nums}
header {padding:1.3rem 0 2rem}
.mast {display:flex;justify-content:space-between;align-items:center;color:var(--blue)}
.mast b {font-weight:800;letter-spacing:-.04em;font-size:1.4rem}
h1,h2 {letter-spacing:-.045em;line-height:1.12;margin:1.4rem 0 .7rem}
h1 {font-size:clamp(2.25rem,6vw,4rem)}
h2 {font-size:clamp(1.7rem,4vw,2.45rem)}
h3,caption {font-weight:700;font-size:1.1rem;margin:1.2rem 0 .45rem;text-align:left}
p {max-width:76ch;color:var(--slate);margin:.85rem 0}
aside {background:#fff2da;border-left:4px solid #99571e;padding:.9rem 1.2rem;margin:1rem 0}
aside h2 {color:#713e16;margin-top:0;font-size:1.5rem}
aside p {color:#4a351f;margin:.5rem 0}
.bar {display:grid;grid-template-columns:7rem 1fr 12rem;gap:.75rem;align-items:center;
  margin:.55rem 0;color:var(--sea)}
.bar+.bar {color:var(--blue)}
.bar strong {text-align:right}
meter {appearance:none;width:100%;height:.86rem;border:none;background:var(--wash);border-radius:3px;
  color:inherit;overflow:hidden}
meter::-webkit-meter-bar {background:var(--wash);border:none}
meter::-webkit-meter-optimum-value {background:currentColor}
meter::-moz-meter-bar {background:currentColor}
.page {display:grid;grid-template-columns:minmax(10rem,18%) 1fr;gap:3.5vw;align-items:start}
nav {position:sticky;top:1rem;max-height:90vh;overflow:auto}
a {color:var(--blue);text-underline-offset:.2em}
nav a,.back {display:block;padding:.55rem}
nav a {text-decoration:none;border-left:3px solid var(--wash)}
a:hover,summary:hover {background:var(--wash);border-color:var(--blue)}
:focus-visible {outline:3px solid var(--sea);outline-offset:-3px}
section {margin-top:2.25rem;padding-top:.5rem;border-top:4px solid var(--wash)}
section:target {border-color:var(--sea)}
details {background:white}
summary {cursor:pointer;color:var(--blue);font-weight:600;padding:.77rem .7rem}
.guide {background:var(--wash);padding:.25rem .65rem;border-radius:.6rem}
.guide p {margin:.5rem .7rem 1rem}
.tables {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1.6rem;align-items:start}
table {border-spacing:0;width:100%;text-align:right;table-layout:fixed;font-size:.88rem}
thead {color:var(--slate)}
td,th {padding:.46rem .28rem;vertical-align:top;border-bottom:1px solid var(--wash)}
th:first-child,td:first-child {width:43%;text-align:left;font-weight:500}
th.group {background:var(--wash);font-weight:650}
ul {list-style:none;margin:0;padding:0}
li {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.45rem 1rem;
  padding:.85rem .7rem;border-top:1px solid var(--wash)}
li>small {grid-column:1/-1}
bdi {font:1.08rem/1.34 Charter,Georgia,serif}
small {display:block;color:var(--slate)}
.back {display:inline-block;margin-top:.7rem}
@media(max-width:970px) {
  .page {display:block}
  nav {display:flex;overflow-x:auto;position:static;margin-bottom:1rem}
  nav a {flex:none;white-space:nowrap;border:0;border-bottom:3px solid var(--wash)}
}
@media(max-width:760px) {
  .tables,li {grid-template-columns:1fr}
  .bar {grid-template-columns:auto 1fr;gap:.2rem;font-size:.91rem;margin:1rem 0}
  .bar meter,.bar>span:nth-child(2) {grid-column:1/-1;grid-row:2}
  header {padding-bottom:.3rem}
  table {font-size:.84rem}
  th:first-child,td:first-child {width:38%}
}
@media print {nav,.back {display:none} .page {display:block} section {break-before:page}}
"""


def write_private(path, value):
    fd, temporary = mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(value)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline", choices=BASELINES, default=BASELINES[0])
    parser.add_argument("--partial", type=Path, metavar="STATUS.json",
                        help="Compare only the completed prefix and report the next incomplete request separately.")
    args = parser.parse_args(argv)
    try:
        a, b = (json.loads(path.read_bytes()) for path in (args.previous, args.new))
        inputs = {args.previous.resolve(), args.new.resolve()}
        status = None
        if args.partial is not None:
            status = json.loads(args.partial.read_bytes())
            check(isinstance(status, dict))
            inputs.add(args.partial.resolve())
        data = compare(a, b, args.baseline, partial=status)
        files = {"Comparison.html": render(data, a, b), "Comparison.csv": spreadsheet(data),
                 "comparison.json": json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)}
        check(all((args.output / name).resolve() not in inputs for name in files))
        args.output.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, content in files.items():
            write_private(args.output / name, content)
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError, OSError):
        parser.error("Could not compare the two normalized reports. Check baseline, stages and output folder.")
    print("Wrote Comparison.html, Comparison.csv and comparison.json")


if __name__ == "__main__":
    main()
