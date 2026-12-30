"""Offline private interview comparison. Run with --generate or explicit paths.

Each run folder holds wire.json and live-receipt-{i}.json. No provider modules,
credentials, user imports or session state are loaded.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import json
import math
import os
from pathlib import Path
from statistics import median
import tempfile
from unicodedata import normalize


ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / "out/private-sol-release"
CHOICES = ("yes", "no", "favourite", "skip")
LABELS = {"combined": "Personality", "twitter": "X", "youtube": "YouTube"}
RUNS = ("Baseline", "Comparison")


class InvalidReport(ValueError):
    pass


def check(condition, reason):
    if not condition:
        raise InvalidReport(reason)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "Duplicate JSON field")
    return obj


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def number(value):
    check(type(value) in (int, float) and math.isfinite(value) and value >= 0, "Invalid measurement")
    return value


def seconds(milliseconds):
    if milliseconds and milliseconds < 100:
        return f"{milliseconds:.3f} ms"
    return f"{milliseconds / 1000:,.2f} s" if milliseconds else "Unmeasured"


def money(value):
    return "$" + f"{value:.5f}"


def swipe(values):
    return f"{median(values):.3f} ms" if values else "Unmeasured"


def identity(text):
    folded = normalize("NFKC", text).casefold()
    return " ".join("".join(c if c.isalnum() else " " for c in folded).split())


@dataclass
class Stage:
    source: str
    nodes: dict
    yes: list
    routes: dict
    paths: int
    prep: float
    save: float | None
    swipes: list
    cost: float
    provider: float | None
    local: float | None

    @property
    def name(self):
        return escape(LABELS.get(self.source, self.source.replace("_", " ").title()))

    @property
    def pivots(self):
        def destination(node, answer):
            target = self.nodes[node]["next"][answer]
            return identity(self.nodes[target]["question"]) if target else None
        return sum(destination(n, "yes") != destination(n, "no") for n in self.yes)


def inspect_deck(wire):
    """Verify all routes, including shared nodes reached at different depths."""
    limit = 8 if wire["source"] == "combined" else 3
    check(wire["version"] == 1 and wire["limit"] == limit, "Unsupported delivery")
    nodes = {}
    for row in wire["nodes"]:
        key = row["id"]
        check(type(key) is int and key > 0 and key not in nodes, "Invalid card ID")
        check(row["kind"] in ("consolidation", "extension") and
              type(row["question"]) is str and len(row["question"]) <= 200 and
              row["question"].endswith("?") and type(row["why"]) is str and
              0 < len(row["why"]) <= 700, "Invalid card")
        check(set(row["next"]) == set(CHOICES), "Incomplete answer set")
        nodes[key] = row

    routes = {}
    names = {key: identity(row["question"]) for key, row in nodes.items()}

    def visit(key, route=(), prior=frozenset()):
        check(type(key) is int and (key == 0 or key in nodes), "Missing destination")
        if key == 0:
            return 1
        check(len(route) < limit and names[key] and names[key] not in prior, "Invalid deck path")
        if key not in routes or len(route) < len(routes[key]):
            routes[key] = route
        return sum(visit(nodes[key]["next"][answer], route + (answer,), prior | {names[key]})
                   for answer in CHOICES)

    root = wire["root"]
    paths = visit(root)
    check(len(routes) == len(nodes), "Unreachable card")
    yes = []
    while root:
        yes.append(root)
        root = nodes[root]["next"]["yes"]
    return nodes, yes, routes, paths if nodes else 0


def load_run(folder, metrics):
    wires, timing = read(folder / "wire.json"), read(metrics)
    rows = timing["completed"]
    check(timing["finished"] is True and len(rows) == len(wires) == timing.get("expectedStages", len(wires)) > 0,
          "An interview is unfinished")
    sources = [w["source"] for w in wires]
    check(sources[-1] == "combined" and len(set(sources)) == len(sources), "Invalid source sequence")
    stages = []
    for i, (wire, row) in enumerate(zip(wires, rows)):
        receipt = read(folder / f"live-receipt-{i}.json")
        source = wire["source"]
        check(receipt["source"] == source and receipt["checksum"] == digest(receipt["result"]),
              f"Receipt mismatch at stage {i+1}")
        check(wire["revision"] == digest([i, receipt["stamp"]]), f"Wrong wire revision at stage {i+1}")
        nodes, yes, routes, paths = inspect_deck(wire)
        check(row["ordinal"] == i + 1 and row["personality"] is (source == "combined") and
              row["abstained"] is (not nodes), f"Metric mismatch at stage {i+1}")
        times = row.get("swipeMs") or []
        check(not times or len(times) == len(yes), f"Yes path mismatch at stage {i+1}")
        swipes = [n for n in map(number, times) if n > 0]
        timing_fields = [number(row[k]) if row.get(k) is not None else None
                         for k in ("commitMs", "providerMs", "localMs")]
        saved, provider, local = timing_fields
        stages.append(Stage(source, nodes, yes, routes, paths, number(row["preparationMs"]),
                            saved, swipes, number(receipt["cost"]), provider, local))
    return stages


def summary(stages, index):
    path_count = sum(len(s.yes) for s in stages)
    saved = [s.save for s in stages if s.save]
    swipes = [ms for s in stages for ms in s.swipes]
    prep = [s.prep for s in stages if s.prep]
    data = [
        ("Questions on the Yes path", path_count),
        ("All reachable cards", sum(len(s.nodes) for s in stages)),
        ("Yes and No diverge", f"{sum(s.pivots for s in stages)} of {path_count}"),
        ("Total preparation", seconds(sum(prep)) if len(prep) == len(stages) else "Incomplete"),
        ("Median preparation", seconds(median(prep)) if prep else "Unmeasured"),
        ("Median local finish" if index else "Median save", seconds(median(saved)) if saved else "Unmeasured"),
        ("Median local step" if index else "Median swipe", swipe(swipes)),
        ("Estimated Sol cost", money(math.fsum(s.cost for s in stages))),
    ]
    return (f'<section class="panel run{index}"><h2>{RUNS[index]}</h2>'
            f'<p>{"iPhone simulator" if not index else "Local preparation"}</p><dl>'
            + "".join(f"<div><dt>{key}</dt><dd>{value}</dd></div>" for key, value in data)
            + "</dl></section>")


def index_table(pairs):
    rows = []
    for i, (old, new) in enumerate(pairs, 1):
        cells = "".join(f"<td>{len(s.yes)}</td><td>{seconds(s.prep)}</td><td>{money(s.cost)}</td>"
                        for s in (old, new))
        rows.append(f'<tr><th scope="row"><a href="#s{i}">{i}. {old.name}</a></th>{cells}</tr>')
    return ("""<section id="sources"><h2>After each connection</h2>
<p>Choose a source for every question and its four possible next steps. The card count follows Yes.</p>
<div class="scroll" tabindex="0" role="region" aria-label="Measurements by connection">
<table><caption>Stage measurements in seconds and US dollars</caption>
<colgroup></colgroup><colgroup span="3"></colgroup><colgroup span="3"></colgroup>
<thead><tr><th scope="col" rowspan="2">Source</th><th scope="colgroup" colspan="3">Baseline</th>
<th scope="colgroup" colspan="3">Comparison</th></tr><tr>"""
            + ('<th scope="col">Cards</th><th scope="col">Prepare</th><th scope="col">Cost</th>' * 2)
            + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div></section>")


def deck_panel(stage, index, run):
    prefix = f"s{index}r{run}q"
    parts = [f'<section class="panel run{run}"><h3>{RUNS[run]}</h3>',
             f'<p class="figures">{seconds(stage.prep)} to prepare · {money(stage.cost)} estimated</p>']
    if stage.provider is not None and stage.local is not None:
        parts.append(f'<p class="fine">Provider request {seconds(stage.provider)} · '
                     f'Other preparation {seconds(stage.local)}</p>')
    finish, step = ("Local finish", "local step") if run else ("Save", "swipe")
    parts.append(f'<p class="fine">{finish} {seconds(stage.save)} · Median {step} {swipe(stage.swipes)}</p>')
    if not stage.nodes:
        return "".join(parts) + "<p>No playable question for this stage.</p></section>"

    # A single question can have distinct continuations on different branches.
    # Address the exact wire node, never deduplicate by question text.
    others = [n for n in stage.routes if n not in stage.yes]
    labels = {key: f"Q{i}" for i, key in enumerate(stage.yes, 1)}
    labels.update({key: f"A{i}" for i, key in enumerate(others, 1)})

    def link(key):
        if not key:
            return '<span class="end">End of this deck</span>'
        return (f'<a href="#{prefix}{key}"><b>{labels[key]}</b> '
                f'{escape(stage.nodes[key]["question"])}</a>')

    parts.append('<h4>Yes path</h4><ol class="path" role="list">' +
                 "".join(f"<li>{link(n)}</li>" for n in stage.yes) + "</ol>")
    parts.append(f'<p class="fine">{len(stage.nodes)} reachable cards · {stage.paths:,} answer paths</p>')
    for key, label in labels.items():
        if label == "Q1":
            parts.append("<h4>On the Yes path</h4>")
        elif label == "A1":
            parts.append("<h4>Other branches</h4>")
        node = stage.nodes[key]
        route = stage.routes[key] if key in others else ("yes",) * stage.yes.index(key)
        route_label = "Start" if not route else "After " + " → ".join(a.title() for a in route)
        parts.append(f'<article id="{prefix}{key}" tabindex="-1"><p class="tag">{label} · '
                     f'{node["kind"].title()}</p><p class="fine">{route_label}</p>'
                     f'<h5>{escape(node["question"])}</h5><p class="reason">{escape(node["why"])}</p>'
                     '<dl class="answers">')
        for answer in CHOICES:
            parts.append(f'<div><dt>{answer.title()}</dt><dd>{link(node["next"][answer])}</dd></div>')
        parts.append(f'</dl><a class="back" href="#s{index}">Back to {stage.name}</a></article>')
    return "".join(parts) + "</section>"


HEADER = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex,nofollow">
<meta name="format-detection" content="telephone=no,email=no,address=no">
<title>Written · Private interview comparison</title>
<style>
* {box-sizing:border-box}
:root {--ink:#202c28;--muted:#4d605a;--line:#d6ded5;--green:#245544;--umber:#804120}
body {margin:0 auto;padding:clamp(16px,4vw,52px);max-width:1220px;color:var(--ink);
  font:1rem/1.55 system-ui,sans-serif;background:#f4f1ea;overflow-wrap:anywhere}
h1,h2,h3,h5 {font:normal 2.3rem/1.1 Georgia,serif;margin:0}
h1 {font-size:clamp(2.5rem,6.3vw,5.1rem);letter-spacing:-.035em;max-width:18ch;margin:.27em 0}
h2 {font-size:clamp(1.85rem,4vw,2.85rem)}
h3,.panel h2 {font-size:2rem;color:var(--accent)}
h4 {font-size:1rem;margin:1.7rem 0 .45rem}
h5 {font-size:clamp(1.35rem,2.2vw,1.73rem);line-height:1.22;margin:.68rem 0}
p {max-width:76ch;margin:.6rem 0}
a {color:var(--accent,var(--green));text-underline-offset:.18em;text-decoration-thickness:.07em}
a:hover {text-decoration-thickness:.15em}
:focus-visible {outline:3px solid #1163ae;outline-offset:3px}
:target {scroll-margin-top:1rem}
article:target {outline:3px solid var(--accent);outline-offset:5px;border:0}
.tag {font-size:.76rem;letter-spacing:.12em;text-transform:uppercase;font-weight:750;color:var(--accent,var(--green))}
.pair {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1.15rem;margin:1.4rem 0}
.run0 {--accent:var(--green)}
.run1 {--accent:var(--umber)}
.panel {background:#fffefa;border-top:4px solid var(--accent);border-radius:5px 5px 18px 18px;
  padding:clamp(16px,2.4vw,30px);font-variant-numeric:tabular-nums}
.panel>p {margin:.3rem 0}
dl {margin:1rem 0 0}
dl div {display:flex;justify-content:space-between;gap:12px;border-top:1px solid var(--line);padding:.52rem 0}
dd {margin:0;font-weight:650;text-align:right}
.answers div {display:grid;grid-template-columns:minmax(5.3rem,19%) auto;justify-content:stretch}
.answers dt {font-weight:650}
.answers dd {text-align:left;font-weight:400}
.end,.fine,.back,.reason,caption {color:var(--muted)}
.end {font-style:italic}
.fine,.back,caption {font-size:.89rem}
.reason {margin:1rem 0}
.back {display:inline-block;margin-top:1rem;padding:.3rem 0}
.stage,#sources {border-top:1px solid #abb9ad;margin-top:3rem;padding-top:1.65rem}
nav {display:flex;flex-wrap:wrap;justify-content:space-between;gap:.85rem}
.path {margin:0;padding:0;list-style:none}
.path li {padding:.45rem 0}
article {margin:1.2rem 0 2rem;border-top:2px solid var(--accent);padding:.65rem 0}
article:last-child {margin-bottom:0}
article p {margin:.23rem 0}
.scroll {overflow-x:auto;border-radius:12px}
table {border-collapse:collapse;background:#fffefa;width:100%;text-align:right;white-space:nowrap;
  font-variant-numeric:tabular-nums;font-size:.95rem}
caption {text-align:left;padding:.45rem 0}
th,td {padding:.66rem .82rem;border-bottom:1px solid var(--line)}
tbody tr:hover {background:#f1efe7}
th[scope=row],th[rowspan] {text-align:left}
th[colspan] {text-align:center;color:white;background:var(--green)}
th[colspan]:last-child {background:var(--umber)}
td:nth-child(5),th:nth-child(4):not([scope=row]) {border-left:1px solid var(--line)}
@media(max-width:760px) {.pair {grid-template-columns:1fr} .stage {margin-top:2rem}}
@media(max-width:400px) {.answers div {display:block} dd {max-width:52%} .answers dd {max-width:none}}
@media print {
  body {background:white;padding:0;font-size:10pt}
  .scroll {overflow:visible}
  th,td {padding:.3rem;font-size:9pt}
  th[colspan] {color:black}
  article {break-inside:avoid}
  .stage {break-before:page}
  nav,.back {display:none}
}
</style>
</head>
<body><header>
<p class="tag">Written &nbsp; / &nbsp; Private interview review</p>
<h1>How the questions change</h1>
<p>The comparison asks Sol to weigh rival explanations before choosing a question.
It also asks what each possible answer would clarify about the person.</p>
<p>Both interviews simulate answering <strong>Yes</strong> at every step. These answers describe
a test path. They do not verify anything about the owner.</p>
<p><a href="#sources">Jump to a connection</a></p>
</header>
<main>"""


def render(baseline, comparison):
    check([s.source for s in baseline] == [s.source for s in comparison], "Source order differs")
    pairs = list(zip(baseline, comparison))
    chunks = [HEADER, '<div class="pair">', summary(baseline, 0), summary(comparison, 1), "</div>",
              """<p><strong>The clocks cover different work.</strong> The baseline measures the iPhone
simulator from the connection request to a playable deck or an abstention. The comparison measures
preparation locally. The two durations cannot establish an end-to-end speed change.
Baseline swipes measure synchronous handling on the simulator. The local steps and finish
measure the comparison code advancing and settling the interview, without a network save.</p>
<p>Sol estimates use the cost on each stage receipt. They exclude photo processing,
hosting and other profile work. All amounts are in US dollars.</p>
<p>Yes and No diverge when the immediate next question differs or only one answer ends the deck.
That count measures routing. It cannot establish whether a question is useful or accurate.</p>""",
              index_table(pairs), """
<p>Each card shows why it was asked and where each answer leads.
<strong>Q</strong> identifies a card on the simulated path. <strong>A</strong> identifies an alternate
card. Follow any link to the exact next card within that deck. Repeated wording may have different
follow-ups. Later stages reflect the original Yes path throughout, with Health kept separate.</p>"""]
    for i, (old, new) in enumerate(pairs, 1):
        next_link = (f'<a href="#s{i+1}">Next · {pairs[i][0].name} →</a>' if i < len(pairs) else "")
        chunks.extend((f'<section class="stage" id="s{i}"><nav aria-label="Stage {i} navigation">',
                       '<a href="#sources">All connections</a>', next_link, "</nav>",
                       f'<p class="tag">Stage {i} of {len(pairs)}</p><h2>{old.name}</h2>',
                       '<div class="pair">', deck_panel(old, i, 0), deck_panel(new, i, 1),
                       "</div></section>"))
    chunks.append('</main><footer><a href="#sources">Back to all connections</a></footer></body></html>')
    return "\n".join(chunks)


def write_private(target, content):
    check(target.suffix.lower() == ".html" and not target.is_symlink(), "Choose a regular HTML output")
    # Create a new private inode first, even when replacing an older report.
    fd, name = tempfile.mkstemp(prefix=".comparison-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true", help="Generate the report using the default locations.")
    parser.add_argument("--baseline", type=Path, help="Baseline directory with wire.json and receipts.")
    parser.add_argument("--baseline-metrics", type=Path)
    parser.add_argument("--comparison", type=Path, help="Comparison directory with wire.json and receipts.")
    parser.add_argument("--comparison-metrics", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if not any(vars(args).values()):
        parser.error("Pass --generate or explicit paths to write a private report")
    folder = args.comparison or RELEASE / "comparative"
    try:
        metrics = args.baseline_metrics
        if metrics is None:
            candidates = list((ROOT/"out/private-sol-flight").glob("interview.*/metrics.json"))
            check(len(candidates)==1, "Select the simulator run with --baseline-metrics")
            metrics = candidates[0]
        old = load_run(args.baseline or RELEASE / "sim", metrics)
        new = load_run(folder, args.comparison_metrics or folder / "metrics.json")
        write_private(args.output or folder / "Comparison.html", render(old, new))
    except InvalidReport as exc:
        parser.error(str(exc))
    except (OSError, KeyError, TypeError, ValueError, OverflowError, AttributeError):
        parser.error("Could not read matching private deliveries, metrics and receipts or write the report")
    print(f"Private comparison written for {len(old)} stages.")


if __name__ == "__main__":
    main()
