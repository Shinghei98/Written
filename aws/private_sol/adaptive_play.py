"""Build the private offline interview player from a normalized discovery report."""
import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sys

if __package__:
    from .discovery_report import ANSWERS, incomplete_notice, index, routes, write_private
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from discovery_report import ANSWERS, incomplete_notice, index, routes, write_private


def _require(valid):
    if not valid:
        raise ValueError("Invalid interview graph")


def _stage(stage):
    """Keep only reachable questions and effects. Omit the evidence inventory."""
    wire = stage["wire"]
    nodes, effects, claims = map(index, (wire["nodes"], stage["effects"], stage["claims"]))
    root = wire["root"]
    _require(type(root) is int and root >= 0 and nodes.keys() == effects.keys())
    cards = {}
    for key, node in nodes.items():
        effect = effects[key]
        ref = effect["claim"]
        _require(key > 0 and type(ref) is int and ref in claims)
        claim = claims[ref]
        question, why = node["question"], node["why"]
        _require(all(isinstance(s, str) and s.strip() for s in
                     (question, why, claim["subject"], claim["relation"])))
        _require(set(node["next"]) == set(effect["answers"]) == set(ANSWERS))
        choices = {}
        for answer in ANSWERS:
            dest, updates = node["next"][answer], effect["answers"][answer]
            _require(type(dest) is int and (dest == 0 or dest in nodes))
            _require(isinstance(updates, list) and all(isinstance(s, str) for s in updates))
            choices[answer] = dict(to=str(dest) if dest else "", changes=updates)
        cards[str(key)] = dict(question=question, why=why, choices=choices,
                               claim=f"#{ref} · {claim['subject']} ({claim['relation']})")
    routes(wire, nodes)  # Reject cycles, invalid roots and inaccessible questions.
    _require(all(isinstance(stage[k], str) and stage[k].strip() for k in ("source", "name")))
    return dict(name=stage["name"], source=stage["source"], root=str(root) if root else "",
                cards=cards)


def _hash(code):
    return b64encode(sha256(code.encode()).digest()).decode()


def render(report):
    stages = [_stage(s) for s in report["stages"]]
    incomplete = incomplete_notice(report)
    title="Offline wording check" if report.get("recheck") else "Interview player"
    notice=("<p class='notice'>This replay uses updated wording checks on the same Sol responses. "
            "Earlier answers stayed fixed. No new requests were made.</p>" if report.get("recheck") else "")
    _require((stages or incomplete) and len({s["source"] for s in stages}) == len(stages))
    # No HTML parser sees user-supplied markup. The script uses only textContent.
    data = json.dumps(stages, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{_hash(STYLE)}'; script-src 'sha256-{_hash(SCRIPT)}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<meta name="referrer" content="no-referrer">
<meta name="format-detection" content="telephone=no,email=no,address=no">
<title>Written · Interview player</title>
<style>{STYLE}</style></head>
<body><header>
  <svg aria-hidden="true" width="34" height="36" viewBox="0 0 34 36" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round">
    <path d="M5 18H11C18 18 15 5 24 5H29M5 18H29M11 18C18 18 15 31 24 31H29"/>
    <circle cx="5" cy="18" r="3" fill="currentColor"/>
  </svg>
  <strong>Written</strong><span>{title}</span><small>Private · Offline</small>
</header>{incomplete}{notice}
<noscript>Open this file in a browser with JavaScript enabled to explore the questions.</noscript>
<main hidden id="player">
  <aside>
    <label for="stage">Choose a stage</label>
    <select id="stage" autocomplete="off"></select>
    <nav id="sources" aria-label="Interview stages"></nav>
  </aside>
  <article>
    <div class="controls"><strong id="name"></strong>
      <button id="back" type="button">← Back</button>
      <button id="reset" type="button">Reset stage</button>
    </div>
    <p id="scope"></p>
    <div id="history"></div>
    <section id="current" aria-labelledby="question">
      <p id="step"></p>
      <h1 tabindex="-1" id="question"></h1>
      <p id="why"></p>
      <p id="claim"></p>
    </section>
    <div id="choices" role="group" aria-label="Choose a simulated answer"></div>
    <button hidden type="button" id="next">Next stage</button>
  </article>
</main>
<footer>Simulations only. Choices stay in this tab and disappear on reload. Keep this file private.</footer>
<script type="application/json" id="data">{data}</script>
<script>{SCRIPT}</script></body></html>"""


SCRIPT = r"""
"use strict";
const byId = id => document.getElementById(id);
const stages = JSON.parse(byId("data").textContent);
const symbols = {yes:"✓", no:"×", skip:"↷", favourite:"★"};
const label = value => value[0].toUpperCase() + value.slice(1);
const paths = stages.map(() => []);
let active = stages.findIndex(s => s.root && s.source !== "health");
if (active < 0) active = stages.findIndex(s => s.source !== "health");
if (active < 0) active = 0;

function add(parent, tag, text, cls) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text) node.textContent = text;
  parent.append(node);
  return node;
}
function changes(parent, values) {
  for (const text of values.length ? values : ["No change recorded."]) {
    add(parent, "span", text, "change");
  }
}
function chooseStage(i) {
  active = i;
  draw();
}
const nav = stages.map((stage, i) => {
  const title = stage.name + (stage.root ? "" : " · No cards");
  add(byId("stage"), "option", title).value = String(i);
  const tab = add(byId("sources"), "button", title);
  tab.onclick = () => chooseStage(i);
  return tab;
});
byId("stage").onchange = event => chooseStage(Number(event.target.value));
byId("back").onclick = () => { paths[active].pop(); draw(); };
byId("reset").onclick = () => { paths[active] = []; draw(); };
byId("next").onclick = () => chooseStage(active + 1);

function draw(focus = true) {
  const stage = stages[active], path = paths[active];
  const last = path[path.length - 1];
  const key = last ? stage.cards[last.key].choices[last.answer].to : stage.root;
  const card = stage.cards[key];
  byId("stage").value = String(active);
  nav.forEach((tab, i) => tab.setAttribute("aria-current", i === active ? "step" : "false"));
  byId("name").textContent = stage.name;
  byId("scope").textContent = stage.source === "health"
    ? "Private fitness review. These answers stay separate from every other stage."
    : "Choices change this stage only. Each later stage starts with the original simulated Yes answers from earlier stages.";
  byId("back").disabled = byId("reset").disabled = !path.length;
  const history = byId("history");
  history.replaceChildren();
  for (const [i, visit] of path.entries()) {
    const previous = stage.cards[visit.key];
    const entry = add(history, "details");
    entry.open = i === path.length - 1;
    const summary = add(entry, "summary");
    add(summary, "strong", label(visit.answer), visit.answer);
    add(summary, "span", previous.question);
    changes(entry, previous.choices[visit.answer].changes);
  }
  history.scrollTop = history.scrollHeight;
  byId("step").textContent = card ? "Question " + (path.length + 1)
    : stage.root ? "End of this path" : "No cards";
  byId("question").textContent = card ? card.question
    : stage.root ? "This branch is complete." : "No question was selected.";
  byId("why").textContent = card ? card.why
    : stage.root ? "Go back to try another answer, or choose a different stage."
    : "This stage has no playable branch. Choose another stage to continue.";
  byId("claim").textContent = card ? "Claim " + card.claim : "";
  byId("next").hidden = !!card || active + 1 >= stages.length;
  const choices = byId("choices");
  choices.replaceChildren();
  if (card) for (const [answer, result] of Object.entries(card.choices)) {
    const button = add(choices, "button", "", answer);
    const title = add(button, "strong");
    add(title, "span", symbols[answer]).setAttribute("aria-hidden", "true");
    add(title, "span", label(answer));
    changes(button, result.changes);
    const next = add(button, "span", "", "next");
    if (result.to) {
      add(next, "b", "Next question");
      add(next, "span", stage.cards[result.to].question);
    } else {
      add(next, "b", "End of this stage");
    }
    button.onclick = () => { path.push({key, answer}); draw(); };
  }
  if (focus) {
    byId("question").focus({preventScroll:true});
    window.scrollTo(0, 0);
  }
}
if (stages.length) {
  byId("player").hidden = false;
  draw(false);
}
"""


STYLE = """
* { box-sizing:border-box }
[hidden], :empty:is(#claim,#history,#choices) { display:none!important }
body { margin:0 auto; max-width:1230px; padding:0 clamp(16px,4vw,55px);
  color:#182c47; background:#f5f8fc; font:16px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  overflow-wrap:anywhere }
button, select { font:inherit; color:inherit; background:transparent; border:0;
  border-radius:9px; text-align:left; cursor:pointer }
button:disabled { opacity:.45; cursor:default }
:focus-visible { outline:3px solid #4859c1; outline-offset:3px }
h1:focus { outline:0 }
header,.controls { display:flex; align-items:center; gap:12px }
header { padding:22px 0; border-bottom:1px solid #d5dfef; color:#475a74 }
.incomplete { margin:16px 0; padding:13px 16px; border-left:3px solid #976312; background:#fff0d4; color:#623415 }
.incomplete small { display:block; margin-top:5px }
header strong { color:#192d48; font:700 27px Georgia,serif; letter-spacing:-1px }
header svg { color:#4356af }
header small { margin-left:auto; font-weight:600 }
main { display:grid; grid-template-columns:clamp(185px,19vw,235px) minmax(0,1fr);
  align-items:start; gap:clamp(26px,5vw,68px); margin:28px 0 }
label, #step { color:#46589c; font-size:14px; font-weight:650 }
label { padding:0 10px }
select { display:none }
nav { margin-top:12px; display:grid; gap:2px }
nav button { padding:10px; font-size:15px }
nav button:hover, .controls button:enabled:hover, #next:hover { background:#e9eef9 }
nav [aria-current=step] { color:#273d92; background:#e1e8fb; font-weight:650 }
nav [aria-current=step]::before { content:"●"; margin-right:8px; font-size:11px }
.controls { gap:5px }
.controls strong { margin-right:auto; font-size:19px }
.controls button, #next { padding:9px; font-size:14px; color:#314789; font-weight:600; flex:none }
p { margin:0 }
#scope,footer { color:#55667b; font-size:14px; max-width:78ch }
#scope { margin:6px 0 22px }
#history { margin:12px 0 24px; border-left:3px solid #c7d3eb; padding-left:14px;
  max-height:clamp(125px,21vh,245px); overflow-y:auto }
details { font-size:14px; padding:3px 0 }
summary { cursor:pointer }
summary strong { color:var(--ink); margin-right:8px }
details .change { color:#485b72; margin:4px 0 0 16px }
h1 { font:normal clamp(29px,3.7vw,46px)/1.12 Georgia,serif; margin:7px 0 12px;
  max-width:33ch; letter-spacing:-.025em }
#why { max-width:72ch; color:#405570 }
#claim { margin-top:9px; font-size:14px; color:#55667b }
#choices { margin-top:23px; display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px }
.yes { --ink:#136350; --tone:#dbf3e9 }
.no { --ink:#963653; --tone:#fee7ec }
.skip { --ink:#425575; --tone:#e6eef9 }
.favourite { --ink:#815209; --tone:#fff0c9 }
#choices button { display:flex; flex-direction:column; padding:18px; background:white;
  border:1px solid #d6dfed; border-radius:16px; min-width:0 }
#choices button:hover { border-color:var(--ink); box-shadow:inset 0 0 0 1px var(--ink) }
#choices button:active { background:var(--tone) }
#choices strong { color:var(--ink); font-size:19px; display:flex; align-items:center; gap:10px; margin-bottom:11px }
#choices strong span:first-child { display:grid; place-items:center; background:var(--tone);
  width:33px; height:33px; border-radius:50%; font-size:21px }
.change { display:block; font-size:14px; line-height:1.45; margin-bottom:7px }
.next { display:grid; gap:3px; width:100%; margin-top:auto; padding-top:12px }
.next b { border-top:1px solid #dee6f0; padding-top:11px; font-size:13px; color:var(--ink) }
#next { margin-top:16px; border:1px solid #c5d1e8 }
footer { padding:15px 0 32px }
@media(max-width:850px) {
  main { display:block; margin-top:16px }
  nav, header>span { display:none }
  header { padding:14px 0 }
  label { padding:0 }
  select { display:block; width:100%; padding:11px; background:white; border:1px solid #c4d2e4; margin:6px 0 12px }
}
@media(max-width:575px) {
  #choices { grid-template-columns:1fr; gap:10px }
  #choices button { padding:15px }
  .controls strong { font-size:16px }
  .controls button { padding:10px 6px }
  header strong { font-size:24px }
}
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    path = parser.parse_args(argv).report
    try:
        if path.suffix.lower() != ".json" or path.is_symlink():
            parser.error("Choose a normalized report.json file")
        write_private(path.with_name("Play.html"), render(json.loads(path.read_bytes())))
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        parser.error("Could not read the normalized report or write the private player")
    print("Wrote Play.html beside the report.")


if __name__ == "__main__":
    main()
