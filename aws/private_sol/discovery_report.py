"""Render an offline owner review next to a normalized discovery report.json."""

import argparse
from base64 import b64encode
from collections import defaultdict, deque
from functools import lru_cache
from hashlib import sha256
from html import escape
import json
from math import isfinite
import os
from pathlib import Path
import tempfile


ANSWERS = ("yes", "no", "skip", "favourite")


def text(value):
    return escape(str(value)) if value is not None else ""


def incomplete_notice(report):
    """Describe a metered but unfinished request outside the playable stages."""
    item = report.get("incomplete")
    if item is None:
        return ""
    stages = report["stages"]
    if (item["status"] != "incomplete" or any(s["source"] == item["source"] for s in stages)
            or any(type(item[k]) is not int or item[k] < 0 for k in ("input_tokens", "output_tokens"))
            or any(type(item[k]) not in (float, int) or not isfinite(item[k]) or item[k] < 0
                   for k in ("seconds", "cost"))):
        raise ValueError("Invalid incomplete stage")
    count = len(stages)
    total = ""
    if count and all("cost" in s for s in stages):
        estimate = sum(s["cost"] for s in stages) + item["cost"]
        total = f" Estimated total including this request is ${estimate:.6f}."
    return (f'<div class="incomplete" role="note"><strong>{text(item["name"])} is incomplete.</strong> '
            f'The response ended before a valid deck was available. '
            f'Only completed stages appear below ({count}). '
            f'<small>This request took {item["seconds"]:,.1f} s and used {item["input_tokens"]:,} '
            f'input tokens and {item["output_tokens"]:,} output tokens. '
            f'Its estimated cost is ${item["cost"]:.6f}.{total}</small></div>')


def entries(rows):
    if not rows:
        return '<p class="dim">None listed</p>'
    return "<ul>" + "".join(f"<li>{text(row)}</li>" for row in rows) + "</ul>"


def index(rows):
    result = {row["id"]: row for row in rows}
    if len(result) != len(rows) or any(type(i) is not int for i in result):
        raise ValueError("Invalid IDs")
    return result


def routes(wire, nodes):
    """Count all answer paths, retaining a short example for each shared node."""
    root = wire["root"]
    pending = deque([(root, ())])
    paths = {}
    while pending:
        key, route = pending.popleft()
        if key == 0 or key in paths:
            continue
        paths[key] = route
        for answer in ANSWERS:
            pending.append((nodes[key]["next"][answer], route + (answer,)))
    if paths.keys() != nodes.keys():
        raise ValueError("Unreachable node")

    @lru_cache(None)
    def count(key):
        if key == 0:
            return 1
        if key in visiting:
            raise ValueError("Circular route")
        visiting.add(key)
        total = sum(count(nodes[key]["next"][a]) for a in ANSWERS)
        visiting.remove(key)
        return total

    visiting = set()
    total = count(root) if root else 0
    yes = []
    while root:
        yes.append(root)
        root = nodes[root]["next"]["yes"]
    return yes, paths, total


def claim_card(prefix, claim, linked, links, on_path):
    cid = claim["id"]
    subject, relation = text(claim["subject"]), text(claim["relation"])
    status, question = text(claim["status"]), text(claim["question"])
    kind = ("Excluded" if status=="excluded" else
            "Yes path" if on_path else "Other branch" if linked else
            "Unselected" if question else "Internal only")
    reason = f'<p>{text(claim["reason"])}</p>' if claim.get("reason") else ""
    alternative = text(claim.get("alternative")) or "None listed"
    return f"""
<details class="item claim" id="{prefix}c{cid}" data-kind="{kind}" data-status="{status}">
  <summary><span class="meta">Claim {cid} · {kind}</span>
    <span class="title"><bdi>{subject}</bdi> <span class="relation">{relation}</span></span>
    <span class="dim">{question}</span>
    <span class="badge">Simulation · {status}</span>
  </summary>
  <div class="body">
    <h4>Why this came up</h4><p>{text(claim["logic"])}</p>
    <h4>Another explanation</h4><p>{alternative}</p>
    <div class="evidence">
      <div><h4>Supporting evidence</h4>{entries(claim["support"])}</div>
      <div><h4>Evidence against</h4>{entries(claim["against"])}</div>
    </div>
    <h4>After the simulated Yes path</h4><p>{status}</p>{reason}
    {links}
  </div>
</details>"""


def coverage_details(cov):
    """Distinguish the screened input from the subset cited by Sol."""
    if not cov.get("actions"):
        return ""
    rows=[]
    for action,count in cov["actions"].items():
        detailed=cov["details_by_action"].get(action,0)
        rows.append(f'<tr><th scope="row">{text(action)}</th><td>{count:,}</td>'
                    f'<td>{detailed:,}</td><td>{count-detailed:,}</td></tr>')
    intro="Only rows with screened details can support a claim."
    if cov.get("frames"):
        intro+=(f' Verified labels supplied detail for {cov["frame_detail"]:,} of '
                f'{cov["frames"]:,} individual images. Aggregate labels may overlap these images.')
    return f"""<details class="coverage dim"><summary>Evidence by action</summary>
      <p>{intro}</p><table>
      <thead><tr><th>Action</th><th>Rows</th><th>With detail</th><th>Action only</th></tr></thead>
      <tbody>{"".join(rows)}</tbody></table></details>"""


def stage_html(stage, number):
    prefix = f"s{number}"
    wire = stage["wire"]
    claims, effects, nodes = map(index, (stage["claims"], stage["effects"], wire["nodes"]))
    if effects.keys() != nodes.keys() or any(e["claim"] not in claims for e in effects.values()):
        raise ValueError("Missing branch information")
    yes, paths, total = routes(wire, nodes)
    labels = {key: f"Q{i}" for i, key in enumerate(yes, 1)}
    others = [key for key in paths if key not in labels]
    labels.update({key: f"B{i}" for i, key in enumerate(others, 1)})
    linked = defaultdict(list)
    for key in labels:
        linked[effects[key]["claim"]].append(key)

    def link(key):
        if not key:
            return '<span class="dim">End of this stage</span>'
        return (f'<a href="#{prefix}q{key}"><strong>{labels[key]}</strong> '
                f'{text(nodes[key]["question"])}</a>')

    source = text(stage["name"])
    observations = stage["observations"]
    count = observations if type(observations) is int else len(observations)
    separate = stage["source"] == "health"
    note = '<p>Health is kept separate from the other stages.</p>' if separate else ""
    if stage.get("note"):
        note += (f'<p><strong>Sol’s note before validation</strong> · {text(stage["note"])}</p>')
    if stage.get("unbound"):
        note += "<h4>Unplayable proposals with missing or ambiguous targets</h4>"
        note += entries([f"Target {o['target']} · {o['question']}" for o in stage["unbound"]])
    if stage.get("coverage"):
        cov = stage["coverage"]
        if stage["source"] == "combined":
            note += f'<p class="dim">Includes {cov["rows"]} indirect Personality observation(s) and all eligible earlier sources. Health is excluded.</p>'
        else:
            note += f'<p class="dim">{cov["detail"]:,} observations with screened detail · {cov["action_only"]:,} action only</p>'
            note += coverage_details(cov)
    retained = stage.get("retained",len(claims))
    parts = [f"""
<section id="{prefix}" data-separate="{int(separate)}">
  <div class="meta">Stage {number:02d} · {count:,} observations</div>
  <h2>{source}</h2>
  <p class="dim">{retained} retained of {len(claims)} proposed · {len(nodes)} anchor nodes · {total:,} answer paths
    · {stage["seconds"]:,.1f} s · ${stage["cost"]:.6f} estimated</p>{note}
  <div class="claims">"""]
    if not claims:
        parts.append('<p class="empty">No claims for this stage.</p>')
    for cid, claim in claims.items():
        cards = linked[cid]
        links = ""
        if cards:
            links = '<h4>Explore answers</h4>' + "".join(f"<p>{link(k)}</p>" for k in cards)
        parts.append(claim_card(prefix, claim, cards, links, any(k in yes for k in cards)))

    parts.append('</div><div class="anchors">')
    if not nodes:
        parts.append('<p class="empty">No anchor was selected for this stage.</p>')
    else:
        trail = "".join(f"<li>{link(k)}</li>" for k in yes)
        parts.append(f'<div class="trail"><h3>Simulated Yes path</h3><ol>{trail}</ol></div>')
    for key, label in labels.items():
        node, effect = nodes[key], effects[key]
        cid = effect["claim"]
        route = ("yes",) * yes.index(key) if key in yes else paths[key]
        path = " → ".join(["Start"] + [answer.title() for answer in route])
        if key in others:
            path = f"Example route · {path}"
        if key == wire["root"]:
            parts.append("<h3>On the Yes path</h3>")
        elif others and key == others[0]:
            parts.append("<h3>Other branches</h3>")
        parts.append(f"""
  <details class="item anchor" id="{prefix}q{key}">
    <summary><span class="meta">{label} · {text(node["kind"])} · Node {key}</span>
      <span class="title">{text(node["question"])}</span>
      <span class="dim">{path}</span>
    </summary>
    <div class="body">
      <h4>Why ask</h4><p>{text(node["why"])}</p>
      <p><a href="#{prefix}c{cid}">Claim {cid} · {text(claims[cid]["subject"])} · View evidence</a></p>
      <h4>What each answer would change</h4>
      <dl>""")
        for answer in ANSWERS:
            changes = effect["answers"][answer]
            detail = entries(changes) if changes else '<span class="dim">No change listed</span>'
            parts.append(f"""<div><dt>{answer.title()}</dt><dd>{detail}
              <p class="next">Next → {link(node["next"][answer])}</p></dd></div>""")
        parts.append("</dl></div></details>")
    parts.append("</div></section>")
    return "".join(parts), len(yes)


def options(items):
    return "".join(f"<option>{text(item)}</option>" for item in sorted(set(items)))


def render(report):
    stages = report["stages"]
    incomplete = incomplete_notice(report)
    recheck=report.get("recheck",False)
    heading="Offline validation replay" if recheck else "Discovery review"
    notice=("<p><strong>Fixed earlier answers.</strong> Each stage reuses its original Sol response. "
            "Changes here did not reach later requests. Times and cost belong to the original run. "
            "This replay made no API calls.</p>" if recheck else "")
    sections, sources, statuses = [], [], []
    cost = n_claims = n_nodes = n_yes = n_retained = 0
    for i, stage in enumerate(stages, 1):
        section, path_length = stage_html(stage, i)
        sections.append(section)
        statuses.extend(c["status"] for c in stage["claims"])
        cost += stage["cost"]
        n_claims += len(stage["claims"])
        n_retained += stage.get("retained",len(stage["claims"]))
        n_nodes += len(stage["wire"]["nodes"])
        n_yes += path_length
        scope = " · Separate" if stage["source"] == "health" else ""
        sources.append(f'<option value="s{i}">{text(stage["name"])}{scope}</option>')

    digest = b64encode(sha256(SCRIPT.encode()).digest()).decode()
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex,nofollow">
<meta name="format-detection" content="telephone=no,email=no,address=no">
<title>Written · Private discovery review</title>
<style>{STYLE}</style>
</head>
<body>
<header>
  <div class="mast"><strong>Written</strong><span class="meta">Private · Offline</span></div>
  <h1>{heading}</h1>{incomplete}{notice}
  <p>Every answer in this run was a simulated <strong>Yes</strong>. Even a claim marked
  “confirmed” describes the simulation. No one verified these claims.</p>
  <p>The report includes all {n_claims:,} proposals, with any exclusions and conditional branches marked separately.
  Retained totals count stage-level claims. The same topic can reappear across sources.</p>
  <div class="stats">
    <div><strong>{n_retained:,}</strong>Retained on this path</div>
    <div><strong>{n_yes:,}</strong>Simulated Yes answers</div>
    <div><strong>{n_nodes:,}</strong>Anchor nodes</div>
    <div><strong>${cost:.4f}</strong>{"Estimated cost of completed stages" if incomplete else "Estimated run cost"}</div>
  </div>
</header>
<main>
  <nav hidden id="filters" aria-label="Explore the review">
    <div class="modes">
      <button id="claims" aria-pressed="true">Claims</button>
      <button id="anchors" aria-pressed="false">Anchor paths</button>
    </div>
    <select id="stage" aria-label="Stage"><option value="">All except Health</option>{"".join(sources)}</select>
    <input type="search" id="find" autocomplete="off" autocorrect="off" spellcheck="false"
      placeholder="Search topics or evidence" aria-label="Search topics, evidence or questions">
    <select id="kind" aria-label="Card selection">
      <option value="">All proposals</option><option>Retained</option><option>Internal only</option>
      <option>Yes path</option><option>Other branch</option><option>Unselected</option><option>Excluded</option>
    </select>
    <select id="status" aria-label="Simulated status"><option value="">All states</option>{options(statuses)}</select>
    <button id="clear">Reset</button>
  </nav>
  <div id="results" hidden><span aria-live="polite" id="count"></span>
    <button id="expand">Expand all</button></div>
  <p id="guide" class="dim"></p>
  <noscript>Open any row to inspect it. Enable JavaScript for search and filters.</noscript>
  {"".join(sections)}
  <p class="empty" id="empty" hidden>No matches. Try a shorter search or reset the filters.</p>
  <a class="top" href="#filters" hidden>↑ Filters</a>
</main>
<footer>Keep this file private. It includes the evidence behind the claims.</footer>
<script>{SCRIPT}</script>
</body>
</html>"""


def write_private(target, content):
    # Replace the old file atomically without following an existing link.
    fd, name = tempfile.mkstemp(prefix=".discovery-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    path = parser.parse_args(argv).report
    try:
        if path.suffix.lower() != ".json":
            parser.error("Choose a normalized report.json file")
        write_private(path.with_name("Discovery.html"), render(json.loads(path.read_bytes())))
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        parser.error("Could not read the normalized report or write the private review")
    print("Wrote Discovery.html beside the report.")


SCRIPT = r"""
"use strict";
const el = id => document.getElementById(id);
const stages = [...document.querySelectorAll("section")];
const items = [...document.querySelectorAll(".item")];
const normal = s => s.normalize("NFKC").toLowerCase().trim();
const search = new Map(items.map(item => [item, normal(item.textContent)]));
// Desktop previews mirror the first paragraph available by tapping each row.
for (const item of items) {
  const preview = document.createElement("span");
  preview.className = "preview";
  preview.setAttribute("aria-hidden", "true");
  preview.textContent = item.querySelector(".body > p").textContent;
  if (preview.textContent) item.querySelector("summary").append(preview);
}
const stage = el("stage"), query = el("find"), kind = el("kind"), statusBox = el("status");
const initial = stages.length && stages.every(s => s.dataset.separate === "1") ? stages[0].id : "";
let mode = "claims", visible = [];

function expansion() {
  el("expand").hidden = !visible.length;
  el("expand").textContent = visible.every(item => item.open) ? "Collapse all" : "Expand all";
}

function update() {
  const claims = mode === "claims";
  el("claims").setAttribute("aria-pressed", String(claims));
  el("anchors").setAttribute("aria-pressed", String(!claims));
  kind.hidden = statusBox.hidden = !claims;
  el("guide").textContent = claims
    ? "Open a claim for evidence and an alternative explanation. Retained includes internal claims. Choose Health separately in the stage menu."
    : "Q marks the simulated Yes path. B marks other branches. Follow any answer to its exact next question. Later stages stay fixed to the original simulation.";
  query.placeholder = claims ? "Search topics or evidence" : "Search anchor paths";
  const words = normal(query.value).split(/\s+/);
  visible = [];
  let shown = 0;
  for (const section of stages) {
    section.hidden = stage.value ? section.id !== stage.value : section.dataset.separate === "1";
    if (section.hidden) continue;
    section.querySelector(".claims").hidden = !claims;
    section.querySelector(".anchors").hidden = claims;
    const panel = section.querySelector("." + mode);
    let matches = 0;
    for (const item of panel.querySelectorAll(".item")) {
      const filter = kind.value === "Retained"
        ? ["excluded", "conditional"].includes(item.dataset.status)
        : Boolean(kind.value && kind.value !== item.dataset.kind);
      item.hidden = (claims && filter)
        || (claims && statusBox.value && statusBox.value !== item.dataset.status)
        || !words.every(word => search.get(item).includes(word));
      if (!item.hidden) {
        matches++;
        visible.push(item);
      }
    }
    for (const group of panel.querySelectorAll(":scope > h3")) {
      let next = group.nextElementSibling;
      while (next && next.hidden && next.matches(".item")) next = next.nextElementSibling;
      group.hidden = !next || !next.matches(".item");
    }
    if (matches === 0 && (normal(query.value) || (claims && (kind.value || statusBox.value)))) {
      section.hidden = true;
    } else {
      shown++;
    }
  }
  el("count").textContent = visible.length + (claims ? " claim" : " anchor node") +
    (visible.length === 1 ? "" : "s") +
    " · " + shown + (shown === 1 ? " stage" : " stages");
  el("empty").hidden = shown > 0;
  expansion();
}

function clearSearch() {
  query.value = kind.value = statusBox.value = "";
}
function updateFromControls() {
  update();
  if (el("results").getBoundingClientRect().top < 0) el("results").scrollIntoView();
}
function follow() {
  const target = el(location.hash.slice(1));
  if (!target || !target.matches(".item")) return;
  const section = target.closest("section");
  if (stage.value || section.dataset.separate === "1") stage.value = section.id;
  if (!visible.includes(target)) {
    mode = target.matches(".claim") ? "claims" : "anchors";
    clearSearch();
    update();
  }
  target.open = true;
  target.querySelector("summary").focus({preventScroll:true});
  target.scrollIntoView({block:"start"});
}
for (const view of ["claims", "anchors"]) {
  el(view).onclick = () => {
    mode = view;
    clearSearch();
    updateFromControls();
  };
}
stage.onchange = () => {
  clearSearch();
  updateFromControls();
};
kind.onchange = statusBox.onchange = query.oninput = updateFromControls;
el("clear").onclick = () => {
  stage.value = initial;
  clearSearch();
  updateFromControls();
};
el("expand").onclick = () => {
  const open = visible.some(item => !item.open);
  visible.forEach(item => item.open = open);
};
document.addEventListener("toggle", expansion, true);
window.addEventListener("hashchange", follow);
document.addEventListener("click", event => {
  const link = event.target.closest("a");
  if (link && link.hash === location.hash) {
    event.preventDefault();
    follow();
  }
});
stage.value = initial;
clearSearch();
document.querySelector("nav").hidden = el("results").hidden = false;
new IntersectionObserver(([entry]) => {
  document.querySelector(".top").hidden = entry.isIntersecting || entry.boundingClientRect.top > 0;
}).observe(el("filters"));
update();
follow();
"""


STYLE = """
:root {--ink:#182f2c;--pine:#165b4c;--fade:#546761;--line:#d5ded6;--paper:#f7f6f0;
  --mint:#e8f0e8;--amber:#8e4821;--offset:6rem;color:var(--ink);background:var(--paper)}
* {box-sizing:border-box}
[hidden] {display:none!important}
body {font:1rem/1.52 -apple-system,BlinkMacSystemFont,system-ui,sans-serif;
  margin:auto;max-width:1160px;padding:0 clamp(14px,4vw,50px);overflow-wrap:anywhere}
header {padding:1.4rem 0 1rem}
.incomplete {margin:1rem 0;padding:.85rem 1rem;border-left:3px solid var(--amber);background:#fff0d4;color:#623415}
.incomplete small {display:block;margin-top:.3rem}
.mast, #results {display:flex;justify-content:space-between;align-items:center;gap:.4rem}
.mast {border-bottom:1px solid var(--line);padding-bottom:.8rem}
.mast strong {font:italic bold 1.65rem Georgia,serif;letter-spacing:-.055em}
h1,h2,.title {font:normal 2rem/1.15 Georgia,serif;letter-spacing:-.03em;margin:.2rem 0}
h1 {font-size:clamp(2.6rem,6vw,4.5rem);margin:1.6rem 0 .6rem}
h2 {font-size:clamp(1.9rem,4vw,2.6rem)}
h3 {font-size:1rem;margin:1.35rem 0 .35rem}
h4,.meta {font-size:.74rem;font-weight:680;letter-spacing:.1em;text-transform:uppercase;color:var(--pine)}
h4 {margin:1.2rem 0 .35rem}
p {max-width:78ch;margin:.35rem 0}
.stats {display:grid;grid-template-columns:repeat(4,1fr);padding:1.2rem 0 0;gap:1rem;
  color:var(--fade);font-size:.86rem;font-variant-numeric:tabular-nums}
.stats div {border-left:2px solid #91af98;padding-left:1rem}
.stats strong {display:block;font:1.85rem Georgia,serif;color:var(--pine)}
nav {display:flex;align-items:center;gap:.5rem;position:sticky;top:0;z-index:2;
  background:var(--paper);padding:.8rem 0;border-bottom:1px solid var(--line)}
button,input,select {height:2.7rem;min-width:0;border:1px solid var(--line);border-radius:.6rem;
  color:var(--ink);background:#fff;font:inherit;font-size:.9rem;padding:0 .65rem}
button,select,summary {cursor:pointer}
select {max-width:18%}
input {flex:1}
button {font-weight:620;border-color:transparent;background:transparent;color:var(--pine)}
.modes {display:flex;flex-shrink:0;padding:.16rem;background:#e2e9e1;border-radius:.75rem}
.modes button {height:2.42rem}
button[aria-pressed=true] {color:white;background:var(--pine)}
:focus-visible {outline:3px solid #2678a8;outline-offset:2px}
#results,.item {scroll-margin-top:var(--offset)}
#results,.dim,footer {color:var(--fade);font-size:.92rem}
#results button {font-size:.88rem;text-decoration:underline;text-underline-offset:.2rem}
#guide {max-width:88ch}
section {padding:1.5rem 0 1.2rem}
section+section {border-top:1px solid #bccbc0}
.claims,.anchors {margin-top:1rem}
.coverage {max-width:46rem}
.coverage summary {padding:.5rem 2.4rem .5rem 0;color:var(--pine);font-weight:600}
.coverage table {width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
.coverage th,.coverage td {border-bottom:1px solid var(--line);padding:.25rem;text-align:right}
.coverage th:first-child {text-align:left}
.item {background:#fffefa;border:1px solid var(--line);border-radius:1rem;margin:.6rem 0}
.item[open] {box-shadow:0 6px 16px #1e453008}
.item:target {border-color:var(--pine);box-shadow:0 0 0 2px #165b4c33}
summary {list-style:none;position:relative;display:grid;grid-template-columns:1fr auto;
  column-gap:.75rem;align-items:center;padding:1rem 3.2rem 1rem 1.25rem;border-radius:inherit}
summary::-webkit-details-marker {display:none}
summary::after {content:"+";position:absolute;right:1.25rem;font-size:1.45rem;color:var(--pine)}
[open]>summary::after {content:"−"}
summary>span {grid-column:1;min-width:0}
.title {font-size:clamp(1.3rem,2.3vw,1.6rem);letter-spacing:-.015em}
.relation {font:500 .93rem/1.35 system-ui,sans-serif;color:var(--fade);letter-spacing:0}
.badge {grid-column:2;grid-row:1/4;background:var(--mint);padding:.22rem .66rem;
  color:var(--pine);font-weight:560;font-size:.8rem;border-radius:1rem}
.body {padding:0 1.25rem 1.3rem;border-top:1px solid var(--line)}
.evidence {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem;margin-top:1.1rem}
.evidence div,.trail {background:var(--mint);padding:1rem;border-radius:.72rem}
.evidence div+div {background:#f7f1e8}
.evidence div+div h4 {color:var(--amber)}
.evidence h4,.trail h3 {margin-top:0}
ol,ul {margin:.3rem 0;padding-left:1.25rem}
ol,li:only-child {list-style:none;padding-left:0}
ul:has(li:only-child) {padding-left:0}
li+li {margin-top:.35rem}
a {color:var(--pine);text-decoration-thickness:1px;text-underline-offset:.2em}
a strong {margin-right:.22rem;font-variant-numeric:tabular-nums}
dl {margin:0}
dl div {display:grid;grid-template-columns:6rem 1fr;gap:1rem;padding:1rem 0;border-top:1px solid var(--line)}
dt {font-weight:650}
dd {margin:0;min-width:0}
dd ul {margin-top:0}
.next {margin:.5rem 0 0;font-size:.95rem}
.empty {font-style:italic;color:var(--fade);margin:1.5rem 0}
.top,.preview {display:none}
footer {border-top:1px solid var(--line);margin-top:2rem;padding:1rem 0 3rem}
@media(hover:hover) {
  a:hover {color:var(--amber);text-decoration-thickness:2px}
  button:not([aria-pressed=true]):hover,summary:hover {background:#edf3ed}
  .item:hover,select:hover,input:hover {border-color:#93ad9c}
  .item:not([open]) summary:hover .preview {display:-webkit-box;-webkit-box-orient:vertical;
    -webkit-line-clamp:4;overflow:hidden;position:absolute;top:100%;left:1rem;right:1rem;
    padding:.65rem 1rem;border-radius:.65rem;z-index:1;color:white;background:var(--ink);
    font-size:.9rem;pointer-events:none;box-shadow:0 6px 14px #24393122}
}
@media(max-width:1000px) {
  :root {--offset:8.2rem}
  nav {flex-wrap:wrap}
  #stage {flex:1;max-width:none}
  input {flex:1 1 40%}
  #kind,#status {max-width:25%}
  nav:has(#kind:not([hidden])) #stage {flex-basis:45%}
}
@media(max-width:720px) {
  :root {--offset:1rem}
  nav {position:static;gap:.35rem}
  .stats,.evidence {grid-template-columns:repeat(2,minmax(0,1fr))}
  input {flex:1 1 100%;font-size:1rem}
  select {font-size:1rem}
  #kind,#status {flex:1;max-width:none}
  summary {grid-template-columns:1fr;padding:1rem 2.4rem 1rem 1rem}
  summary::after {right:.8rem;top:.5rem}
  .badge {grid-area:auto;justify-self:start;margin-top:.4rem}
  .body {padding:0 1rem 1rem}
  .evidence,dl div {grid-template-columns:1fr;gap:.42rem}
  .modes {flex:1 1 100%}
  .modes button {flex:1}
  #results {flex-wrap:wrap}
  .top {display:block;position:fixed;right:1rem;bottom:1rem;background:var(--pine);color:white;
    text-decoration:none;border-radius:2rem;padding:.7rem 1rem;box-shadow:0 4px 16px #172d252d}
}
@media print {
  nav,#results,.top {display:none}
  body {background:white;font-size:10pt}
  summary {break-after:avoid}
  section {break-before:page}
}
"""


if __name__ == "__main__":
    main()
