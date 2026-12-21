"""Read-only comparison of two already permission-checked, private inventories."""
from __future__ import annotations

from base64 import b64encode
from hashlib import sha256
import json


def _fields(row, names):
    # Never carry through arbitrary model fields, answer history or raw records.
    fields = {key: row[key] for key in names.split() if key in row}
    if any(isinstance(value, (dict, list, tuple)) for value in fields.values()):
        raise ValueError("Expected scalar report fields")
    return fields


def _project(payload):
    cited = set()
    data = _fields(payload, "model four_stage consolidated roles")
    for side in ("old", "new"):
        data[side] = {}
        for group, keys, refs in (
            ("claims", "id label kind confidence reason motive alternative review parent_id route", "ids"),
            ("questions", "id question intent reason gate", "evidence_ids"),
        ):
            rows = data[side][group] = []
            for number, item in enumerate(payload[side][group], 1):
                if not isinstance(item[refs], (tuple, list)):
                    raise ValueError("Expected citation list")
                ids = list(dict.fromkeys(item[refs]))
                cited.update(ids)
                row = {**_fields(item, keys), refs: ids}
                row["id"] = row.get("id") or f"{side}-{number}"
                rows.append(row)
            if len({r["id"] for r in rows}) != len(rows):
                raise ValueError("Duplicate item ID")

    data["evidence"] = [_fields(row, "id source action date context event")
                        for row in payload["evidence"] if row["id"] in cited]
    if len(data["evidence"]) != len(cited) or {r["id"] for r in data["evidence"]} != cited:
        raise ValueError("Missing or duplicate cited evidence")
    for delta, group in (("claim_delta", "claims"), ("card_delta", "questions")):
        lookup = {side: {item["id"] for item in data[side][group]} for side in ("old", "new")}
        rows = data[delta] = []
        for item in payload[delta]:
            row = _fields(item, "status old_id new_id shared note")
            if row["status"] not in ("same", "changed", "new", "previous", "reworded", "refocused", "claim",
                                     "retained", "merged", "detail", "archived"):
                raise ValueError("Unknown comparison status")
            for side in lookup:
                key = row.get(side + "_id")
                if key is not None and key not in lookup[side]:
                    raise ValueError("Unknown comparison item")
            related = item.get("related") or []
            opposite = lookup["old" if row.get("new_id") else "new"]
            if not isinstance(related, (list, tuple)) or any(key not in opposite for key in related):
                raise ValueError("Unknown related item")
            rows.append(dict(row, related=related))
    return data


def _digest(text):
    return b64encode(sha256(text.encode()).digest()).decode()


def render(payload: dict) -> str:
    """Return standalone HTML. The caller saves it privately with encoding='utf-8-sig'."""
    data = json.dumps(_project(payload), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    # The HTML parser recognizes script end tags even inside JSON strings.
    data = data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none';
form-action 'none'; connect-src 'none'; style-src 'sha256-{_digest(_STYLE)}'; script-src 'sha256-{_digest(_SCRIPT)}'">
<title>Written · Private profile comparison</title>
<style>{_STYLE}</style></head>
<body><main>
<header>
  <div class="brand"><svg width="28" height="32" viewBox="0 0 32 36" aria-hidden="true" fill="currentColor">
    <path d="M8 33Q11 21 23 11" fill="none" stroke="currentColor" stroke-width="2"/>
    <path d="M17 17Q14 6 30 2Q28 16 17 17M12 23Q1 21 3 8Q14 12 12 23M12 26Q18 17 29 21Q23 31 12 26"/>
  </svg>Written</div>
  <span id="model"></span>
  <span class="privacy"><svg width="15" height="16" viewBox="0 0 16 18" fill="none" aria-hidden="true"
    stroke="currentColor" stroke-width="1.6"><rect x="2" y="8" width="12" height="9" rx="2"/>
    <path d="M4 8V5a4 4 0 0 1 8 0v3M8 11v3"/></svg> Private · Offline</span>
</header>
<h1>{"Activities and interests" if payload.get("roles") else "Consolidated profile" if payload.get("consolidated") else "Four-stage profile comparison" if payload.get("four_stage") else "Profile comparison"}</h1>
<p class="intro">{"The compact profile was built from frozen claims with prior questions and judgments withheld. Open an evidence row to check its source. Conditional cards appear only after Yes." if payload.get("consolidated") else "The blind replay used the original observations, including recorded photo descriptions and text extracted from images (OCR). It had no access to previous answers and did no new image processing."}</p>
<div class="overview" role="group" aria-label="Choose what to compare">
  <button id="claims"><b>Claims</b><span></span><small>Previous → new</small></button>
  <button id="questions"><b>Ambiguity cards</b><span></span><small>Previous → new</small></button>
  <div id="coverage"></div>
</div>
<p id="guide"></p>
<p class="hint">Pairings are approximate. Matching wording can hide changes in reasoning or evidence.
Shared citations can support different conclusions. Event IDs estimate how often something happened.
{"Numbers in qualification notes are local to each review. Open Inspect evidence for original IDs." if payload.get("four_stage") else ""}</p>
<section id="controls" aria-label="Filter comparisons">
  <div class="filters">
    <input type="search" id="search" aria-label="Search text, IDs or evidence"
      placeholder="Search text, IDs or evidence" autocomplete="off" autocorrect="off" spellcheck="false">
    <select id="source" aria-label="Source"></select>
    <select id="kind" aria-label="Claim type or card intent"></select>
    <select id="confidence" aria-label="Claim confidence"></select>
    <button id="clear">Reset</button>
  </div>
  <div class="bar">
    <div id="statuses" role="group" aria-label="Filter by change"></div>
    <span id="count" role="status"></span>
    <nav aria-label="Results pages"></nav>
  </div>
</section>
<div id="results"></div>
<nav aria-label="More results pages"></nav>
<noscript>Open this local file in a browser with JavaScript enabled to compare the two runs.</noscript>
</main>
<script type="application/json" id="data">{data}</script>
<script>{_SCRIPT}</script></body></html>"""


_STYLE = """
*{box-sizing:border-box}
:root{--ink:#1b3029;--pine:#195540;--muted:#54665e;--rule:#d4dcd4;--soft:#edf4ed;
  font:16px/1.52 system-ui,sans-serif;color:var(--ink);background:#f8f8f3}
body,h1,h2,p{margin:0}
main{max-width:1160px;margin:auto;padding:0 clamp(16px,4vw,48px) 56px;overflow-wrap:anywhere}
header,.brand,.privacy,.overview,.filters,.bar,#statuses,nav,.meta,.top,.stats,.record{
  display:flex;align-items:center;gap:9px;flex-wrap:wrap}
header{padding:18px 0;border-bottom:1px solid var(--rule);color:var(--muted);font-size:13px}
.brand{color:var(--pine);font:600 25px Georgia,serif;letter-spacing:-1px;margin-right:auto;gap:5px}
#model{margin-right:12px}
.privacy{gap:6px;font-weight:600;color:var(--pine)}
h1,h2,.overview button span{font:normal clamp(34px,5vw,50px)/1.1 Georgia,serif;letter-spacing:-.036em}
h1{margin:30px 0 10px}
.intro{max-width:90ch;color:#41584d}
button,input,select{font:inherit;font-size:14px;min-height:40px;padding:8px 13px;border:1px solid #a9b9ae;
  background:white;color:inherit;border-radius:9px;max-width:100%}
button,select,summary{cursor:pointer}
button{font-weight:550}
button:hover:enabled,select:hover{border-color:var(--pine);background:var(--soft)}
:focus-visible{outline:3px solid #b15227;outline-offset:3px}
button:disabled{opacity:.45;cursor:default}
.overview{align-items:stretch;gap:12px;margin:24px 0 14px}
.overview button{flex:1 1 225px;padding:15px 19px;text-align:left;border-radius:13px;border-color:var(--rule);
  font-weight:600;position:relative}
.overview button span{display:inline-block;margin:4px 12px 0 0;font-size:30px;font-variant-numeric:lining-nums tabular-nums}
.overview button b{display:block}
.overview button small{font-size:12px;font-weight:500;white-space:nowrap}
.overview button:after{position:absolute;content:'↗';top:12px;right:16px;font-size:20px}
.overview button[aria-pressed=true]:after{content:'↓'}
button[aria-pressed=true],button[aria-pressed=true]:hover:enabled{color:#fff;background:var(--pine);border-color:var(--pine)}
#coverage{display:grid;gap:2px;align-content:center;padding:8px 18px;min-width:175px}
#coverage strong,#coverage span{font-size:15px;color:var(--ink)}
#coverage,#guide,.hint,#count,.meta,.stats,.top,.record,nav,.evidence,.related{font-size:13px;color:var(--muted)}
#guide{font-size:15px;color:var(--ink);font-weight:500}
.hint{margin:3px 0 20px}
#controls{border-top:1px solid var(--rule);padding-top:18px;scroll-margin-top:10px}
input{flex:1 1 300px;min-width:0;padding-left:14px}
select{flex:1 1 168px;max-width:220px}
#clear{border:0;color:var(--pine);background:none;text-decoration:underline;text-underline-offset:3px}
.bar{margin:14px 0 15px}
#statuses{margin-right:auto;gap:4px}
#statuses button,nav button{min-height:34px;padding:6px 10px;font-size:13px}
#statuses button{border-color:transparent;background:transparent}
#statuses button[aria-pressed=true]{background:#dcebe0;color:#154934}
#statuses button:hover{border-color:var(--pine)}
#count,nav,#statuses{font-variant-numeric:tabular-nums}
nav{justify-content:center;gap:6px}
article,.empty{background:#fff;border-radius:14px;border:1px solid var(--rule);margin:0 0 16px;overflow:hidden}
.top{padding:12px 20px;gap:12px}
.tag{font-weight:650;background:#edf0ed;border-radius:6px;padding:3px 9px;color:#485c53}
.changed,.refocused,.reworded{color:#814413;background:#fbeedc}
.claim{color:#17566e;background:#e0eff6}
.new{color:var(--pine);background:#dbefe3}
.previous{color:#59496b;background:#efeaf5}
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
.side{padding:18px 21px;border-top:1px solid var(--rule);min-width:0;display:flex;flex-direction:column}
.side:only-child{grid-column:1/-1}
.after{background:#f4f8f3}
.side+.side{border-left:1px solid var(--rule)}
.meta strong,.record strong{color:var(--pine)}
.meta{gap:7px}
h2{font-size:clamp(21px,2.4vw,25px);letter-spacing:-.018em;line-height:1.24;margin:9px 0}
.side p,.context{white-space:pre-wrap;font-size:15px}
.side p{margin-bottom:8px}
.side p b{font-size:13px;color:var(--pine);margin-right:6px}
.stats{margin-top:auto;padding-top:6px}
details{border-top:1px solid var(--rule)}
summary{font-weight:600;color:var(--pine);font-size:14px;padding:12px 20px}
summary:hover{background:var(--soft)}
summary:focus-visible{outline-offset:-4px}
summary::marker{font-size:.85em}
.cite,.related>div{padding:14px 20px;border-top:1px solid #e4eae4}
.record .tag{font-size:12px}
.context{margin:6px 0;color:var(--ink)}
code{font:12px/1.5 ui-monospace,monospace;white-space:pre-wrap;user-select:all}
.related button,.more{min-height:34px;font-size:13px;text-align:left}
.more{margin:12px 20px}
.empty{padding:32px;text-align:center}
@media(max-width:760px){
  .pair{grid-template-columns:1fr}.side+.side{border-left:0}
  #coverage{display:flex;align-items:center;flex-basis:100%;gap:12px;padding:0}
  .overview button{flex:1 1 0;min-width:0;padding:13px}
  .overview button:after{display:none}.overview button span{font-size:clamp(19px,5vw,26px)}
  .overview button small{display:block;margin-top:4px}
  #statuses{flex-basis:100%;margin-bottom:6px}#count{margin-right:auto}
  select{flex:1 1 115px;max-width:100%;min-width:0}
  input{flex-basis:100%}
}
@media(max-width:490px){
  #model{order:3;flex-basis:100%}h1{margin-top:20px}
  .overview{gap:8px;margin-top:18px}.overview button{font-size:13px}
  #statuses button{padding:6px}#clear{padding:5px}select{flex:1 1 40%}
  .top,.side,.cite,summary{padding:13px 15px}.side p,.intro{font-size:15px}
}
"""


_SCRIPT = r"""
"use strict";
const $ = id => document.getElementById(id);
const data = JSON.parse($("data").textContent);
const format = n => n.toLocaleString("en-US");
const count = (n, label) => format(n) + " " + label + (n === 1 ? "" : "s");
const clean = text => String(text || "").normalize("NFKC").toLowerCase().trim();
const words = text => String(text || "").replaceAll("_"," ").replace(/^./, c=>c.toUpperCase());
const unique = values => Array.from(new Set(values.filter(Boolean)));
const labels = {compact:"Consolidated",all:"All",retained:"Retained",merged:"Merged",detail:"Supporting detail",archived:"Evidence only",new:"New only",changed:"Possible change",same:"Same wording",
  reworded:"Reworded",refocused:"Refocused",claim:"Claim only",previous:"Previous only"};
const pageSize = 20;
const evidence = new Map(data.evidence.map(e=>[e.id,e]));
const indexes = {};
let current, rows, status, page;

function el(tag, text, style) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (style) node.className = style;
  return node;
}
function button(text, handler, style) {
  const b = el("button",text,style);
  b.onclick = handler;
  return b;
}
function options(id, label, values) {
  $(id).replaceChildren(new Option(label,""));
  for (const value of unique(values).sort()) $(id).add(new Option(words(value),value));
}
function panel(label, style, populate) {
  const panel = el("details",null,style);
  panel.append(el("summary",label));
  panel.addEventListener("toggle",()=>populate(panel),{once:true});
  return panel;
}
function summary(ids) {
  const records = ids.map(id=>evidence.get(id));
  const events = unique(records.map(e=>e.event));
  const sources = unique(records.map(e=>e.source)).map(words);
  let detail = events.length ? count(events.length,"event") : "Events unknown";
  if (events.length && records.some(e=>!e.event)) detail += " + "+count(records.filter(e=>!e.event).length,"ungrouped record");
  return ids.length ? [count(ids.length,"citation"),detail,sources.join(", ")].join(" · ") : "No linked evidence";
}
function side(item, after) {
  const box = el("section",null,after?"side after":"side");
  const meta = el("div",null,"meta");
  meta.append(el("strong",(after?"New":"Previous")+" #"+format(item.number)),
    el("span",[item.kind || item.intent,item.confidence].filter(Boolean).map(words).join(" · ")));
  box.append(meta,el("h2",item.label || item.question));
  if (item.gate) box.append(el("strong",item.gate));
  const parent = item.parent_id && indexes[after?"new":"old"].get(item.parent_id);
  for (const [title,value] of [["",item.reason],["Possible motive",item.motive],["Alternative",item.alternative],
      ["Qualification",item.review],["Card decision",item.route],["Broader interest",parent?.label]]) {
    if (!value) continue;
    const line = el("p");
    if (title) line.append(el("b",title));
    line.append(document.createTextNode(value));
    box.append(line);
  }
  box.append(el("div",summary(item.refs),"stats"));
  return box;
}
function citation(e, origin) {
  const box = el("div",null,"cite");
  const info = el("div",null,"record");
  info.append(el("span",origin,"tag"),el("strong",e.source || "Source unknown"),
    el("span",e.action || "Action unknown"),el("span",e.date || "Date unknown"));
  const context = el("p",e.context || "Context unavailable","context");
  context.dir = "auto";
  box.append(info,context,el("code",e.id+" · Event "+(e.event || "unknown")));
  return box;
}
function article(row, query) {
  const {before,after,delta,refs} = row;
  const card = el("article");
  const top = el("div",null,"top");
  top.append(el("span",labels[delta.status],"tag "+delta.status));
  if (before && after) top.append(el("span",count(delta.shared,"shared citation")));
  if (delta.note) top.append(el("span",delta.note,"meta"));
  const pair = el("div",null,"pair");
  if (before) pair.append(side(before,false));
  if (after) pair.append(side(after,true));
  card.append(top,pair);
  if (delta.related.length) {
    const target = after ? "old" : "new";
    const label = after ? "previous" : "new";
    card.append(panel("Shares evidence with "+count(delta.related.length,label+" item"),"related",box=>{
      for (const key of delta.related) {
        const other = indexes[target].get(key);
        const line = el("div");
        line.append(button("#"+other.number+" · "+(other.label || other.question),()=>{
          $("search").value = key;
          reset(false);
          $("controls").scrollIntoView();
          $("search").focus({preventScroll:true});
        }),el("div",key));
        box.append(line);
      }
    }));
  }
  card.append(panel("Inspect evidence · "+format(refs.length),"evidence",box=>{
    const ids = [before && "Previous "+before.id,after && "New "+after.id].filter(Boolean);
    const rowId = el("div",null,"cite");
    rowId.append(el("code",ids.join("  ·  ")));
    box.append(rowId);
    const oldRefs = new Set(before?.refs), newRefs = new Set(after?.refs);
    // Surface a matching record first without hiding contrary or qualifying evidence.
    const order = refs.slice();
    if (query) order.sort((a,b)=>Number(evidence.get(b).search.includes(query))-Number(evidence.get(a).search.includes(query)));
    let start = 0;
    const more = button("Show more evidence",next,"more");
    function next() {
      for (const id of order.slice(start,start+pageSize)) {
        const origin = oldRefs.has(id) ? (newRefs.has(id)?"Both":"Previous") : "New";
        box.append(citation(evidence.get(id),origin));
      }
      start += pageSize;
      if (start < order.length) box.append(more);
      else more.remove();
    }
    next();
  }));
  return card;
}
function paginate(nav, pages) {
  nav.replaceChildren();
  if (pages<2) return;
  function move(step) {
    update(page + step);
    $("controls").scrollIntoView();
  }
  const prev = button("‹",()=>move(-1)), next = button("›",()=>move(1));
  prev.setAttribute("aria-label","Previous page");
  next.setAttribute("aria-label","Next page");
  prev.disabled = page===0;
  next.disabled = page+1===pages;
  nav.append(prev,el("span",format(page+1)+" / "+format(pages)),next);
}
function update(offset=0) {
  page = offset;
  const query = clean($("search").value), source = $("source").value, kind = $("kind").value;
  const confidence = $("confidence").value, key = $("search").value.trim();
  const exact = indexes.old.has(key) || indexes.new.has(key);
  const filtered = rows.filter(r=>
    r.items.some(i=>(!exact || i.id===key) && (!kind || (i.kind || i.intent)===kind) &&
      (!confidence || i.confidence===confidence) && (!source || i.refs.some(id=>evidence.get(id).source===source))) &&
    (!query || r.items.some(i=>i.search.includes(query)) || r.refs.some(id=>evidence.get(id).search.includes(query))));
  const matches = key => key==="all" ? filtered.filter(r=>r.delta.status!=="compact") : filtered.filter(r=>r.delta.status===key);
  for (const b of $("statuses").children) {
    const key = b.dataset.status;
    b.hidden = key!=="all" && !rows.some(r=>r.delta.status===key);
    b.textContent = labels[key]+" "+format(matches(key).length);
    b.setAttribute("aria-pressed",key===status);
  }
  const selected = matches(status);
  const start = page*pageSize, end = Math.min(selected.length,start+pageSize);
  $("count").textContent = selected.length ? format(start+1)+"–"+format(end)+" of "+count(selected.length,"row") : "0 rows";
  for (const nav of document.querySelectorAll("nav")) paginate(nav,Math.ceil(selected.length/pageSize));
  $("results").replaceChildren(...selected.slice(start,end).map(r=>article(r,query)));
  if (!selected.length) $("results").append(el("p",rows.length?"No rows match these filters.":"No items to compare.","empty"));
}
function reset(clearSearch=true) {
  status = data.consolidated && clearSearch ? "compact" : "all";
  $("kind").value = $("source").value = $("confidence").value = "";
  if (clearSearch) $("search").value = "";
  update();
}
function select(group) {
  current = group;
  for (const key of ["claims","questions"]) $(key).setAttribute("aria-pressed",key===group);
  $("guide").textContent = group==="claims"
    ? (data.roles ? "Consolidated shows each new claim once. All compares the two profiles. Tentative activities are possibilities awaiting confirmation." : data.consolidated ? "Consolidated shows each new claim once. All traces every original claim, including evidence that was set aside." : data.four_stage
       ? "The previous replay and the four-stage replay used the same observations. Matches compare meaning and scope. More than one claim may lead to the same finding."
       : "Previous counts include observations. The new run focuses on personal claims. Matching uses label, type and shared evidence.")
    : "The fresh deck was generated without answer history. Afterward, a separate comparison matched related questions. Several earlier cards can lead to one new question.";
  for (const key of ["old","new"]) {
    indexes[key] = new Map(data[key][group].map((item,i)=>[item.id,{
      ...item,number:i+1,refs:item.ids || item.evidence_ids,search:clean(Object.values(item).join(" "))
    }]));
  }
  rows = data[group==="claims"?"claim_delta":"card_delta"].map(delta=>{
    const before = indexes.old.get(delta.old_id), after = indexes.new.get(delta.new_id);
    const items = [before,after].filter(Boolean);
    return {before,after,items,delta,refs:unique(items.flatMap(i=>i.refs))};
  });
  if(data.consolidated) for(const after of indexes.new.values()) {
    rows.push({after,items:[after],refs:after.refs,delta:{status:"compact",related:[]}});
  }
  // Start with the new inventory in its own order, then the unmatched earlier items.
  rows.sort((a,b)=>(a.after?.number ?? Infinity)-(b.after?.number ?? Infinity));
  options("kind",group==="claims"?"All claim types":"All card intents",
    rows.flatMap(r=>r.items.map(i=>i.kind || i.intent)));
  options("source","All sources",rows.flatMap(r=>r.refs.map(id=>evidence.get(id).source)));
  options("confidence","All confidence levels",rows.flatMap(r=>r.items.map(i=>i.confidence)));
  $("confidence").hidden = group==="questions";
  reset(Boolean(data.consolidated));
}
for (const e of data.evidence) e.search = clean(Object.values(e).join(" "));
$("model").textContent = data.model || "";
$("coverage").append(el("strong",count(evidence.size,"cited record")),
  el("span",count(unique(data.evidence.map(e=>e.source)).length,"source")));
for (const group of ["claims","questions"]) {
  const previous = format(data.old[group].length), fresh = format(data.new[group].length);
  const tab = $(group);
  tab.setAttribute("aria-label",tab.firstChild.textContent.trim()+", previous "+previous+", new "+fresh);
  tab.querySelector("span").textContent = previous+" → "+fresh;
  tab.onclick = ()=>{if (current!==group) select(group)};
}
for (const key of Object.keys(labels)) {
  const b = button("",()=>{status=key;update()});
  b.dataset.status = key;
  $("statuses").append(b);
}
$("search").oninput = $("kind").onchange = $("confidence").onchange = $("source").onchange = ()=>update();
$("clear").onclick = ()=>reset();
select("claims");
"""
