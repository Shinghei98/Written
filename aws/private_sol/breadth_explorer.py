"""Self-contained local comparison of source decks, evidence and claim recovery."""
from collections import Counter
from hashlib import sha256
from base64 import b64encode
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adaptive_play import _stage
from breadth_run import DEST, previous, adaptive, check, read
from discovery_report import write_private


def stage_view(stage):
    view = _stage(stage)
    groups = {g["target"]: g for g in stage.get("groups", [])}
    by_id = {c["id"]: c for c in stage["claims"]}
    active = [c for c in by_id.values() if c["status"] not in ("excluded","conditional")]
    check(len(active)==stage["retained"] and len(by_id)==len(stage["claims"]))
    entries = []
    for c in stage["claims"]:
        group = groups.get(c["id"])
        data = {k:c[k] for k in ("id","subject","relation","form","status","support","against","reason","logic","alternative")}
        if group:
            data.update(scope=group["scope"], why=group["why"], rival=group["rival"],
                        members=[by_id[k]["subject"] for k in group["members"]])
        entries.append(data)
    return dict(view, entries=entries, retained=len(active), groups=len(groups),
                types=Counter(c["relation"] for c in active), note=stage["note"],
                seconds=stage["seconds"], ready=stage["ready_seconds"], cost=stage["cost"])


def build(partial=False):
    prefix = "partial-" if partial else ""
    summary = read(DEST/(prefix+"summary.json"))
    all_rows = []
    for report in [DEST/(prefix+"report.json"),previous.DEST/"report.json",adaptive.DEST/"partial-report.json"]:
        rows = read(report)["stages"]
        all_rows.append({s["source"]:stage_view(s) for s in rows})
        check(len(rows)==len(all_rows[-1]))
    check(list(all_rows[0])==list(all_rows[1])[:len(all_rows[0])])
    check(list(all_rows[2])==list(all_rows[1])[:-1])
    data = dict(stages=[], partial=partial, summary=summary, distribution=[])
    for d in all_rows:
        sources = [d[s] for s in summary["matched"]]
        distribution = Counter()
        for stage in sources:
            distribution.update(stage["types"])
            distribution["Withheld"] += sum(c["status"]=="excluded" for c in stage["entries"])
            distribution["Conditional"] += sum(c["status"]=="conditional" for c in stage["entries"])
            distribution["Proposed"] += len(stage["entries"])
            distribution["Retained outside context"] += stage["retained"]-stage["types"]["context"]
        data["distribution"].append(distribution)
    for source, row in all_rows[0].items():
        data["stages"].append(dict(name=row["name"],source=source,
            runs=[d.get(source) for d in all_rows]))
    q = DEST/(prefix+"quality.json")
    if q.exists():
        data["quality"]=read(q)
    audit = DEST/(prefix+"audit.json")
    if audit.exists():
        a = read(audit)
        if len(a["stages"])==len(data["stages"]):
            data["blocked"]=[dict(name=s["name"],cost=checkrow["worker_reservation"]["reserved_total"])
                             for s,checkrow in zip(data["stages"],a["stages"],strict=True)
                             if not checkrow["worker_reservation"]["allowed"]]
    return data


def render(data):
    def h(text):
        return b64encode(sha256(text.encode()).digest()).decode()
    raw = json.dumps(data,ensure_ascii=True,separators=(",",":"),allow_nan=False).replace("<",r"\u003c")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{h(STYLE)}'; script-src 'sha256-{h(SCRIPT)}'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer"><meta name="robots" content="noindex,nofollow">
<title>Written · Three interviews</title><style>{STYLE}</style></head>
<body><main>
<header><b>Written</b><span>Private &nbsp; / &nbsp; Offline</span></header>
<h1>Three interviews</h1>
<p id="scope"></p>
<details class="summary"><summary>Compare all connections</summary><div id="totals"></div></details>
<div class="bar"><label>Connection <select id="source"></select></label>
<nav><button id="interview" aria-pressed="true">Questions</button><button id="inventory" aria-pressed="false">Claims &amp; evidence</button></nav></div>
<div id="filter" hidden>
<label>Search <input id="find" type="search" placeholder="Subject or evidence"></label>
<label>Show <select id="show"><option>Retained</option><option>All proposals</option><option>Consolidated</option><option>Conditional</option><option>Excluded</option></select></label>
<label>Relation <select id="relation"><option value="">All relations</option></select></label>
</div>
<div id="compare"></div><p id="foot"></p>
<noscript>Enable JavaScript to explore these saved results.</noscript>
</main><script id="data" type="application/json">{raw}</script><script>{SCRIPT}</script></body></html>"""


STYLE="""
*{box-sizing:border-box}
body{margin:0;color:#213735;background:#f7f6f0;font:16px/1.5 -apple-system,BlinkMacSystemFont,Arial,sans-serif}
main{max-width:1500px;padding:24px 4vw 70px;margin:auto}
header,.bar,nav,#filter{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header{border-bottom:1px solid #d3dcd6;padding-bottom:12px}
header b{font-family:Georgia,serif;font-size:26px}
header span,label,.small,small{color:#536865;font-size:13px}
h1,h3{font-family:Georgia,serif;font-weight:400;line-height:1.15;margin:20px 0 12px;font-size:clamp(32px,4vw,52px)}
h2{font-size:18px;margin:0 0 3px}
h3{font-size:clamp(22px,1.8vw,30px)}
p{margin:7px 0 12px}
details{border-top:1px solid #dde4df;padding:11px 0}
details.summary{background:#e6eee8;padding:13px 18px;border:0;border-radius:12px}
summary{font-weight:600;cursor:pointer}
.bar{margin:20px 0 16px}nav{gap:5px}
button,input,select{font:inherit;color:inherit;max-width:100%;padding:9px 12px;border-radius:9px;border:1px solid #bdccc6;background:#fff}
button,select{cursor:pointer}
button[aria-pressed=true],.next:hover{background:#18574e;color:white}
label{font-weight:600;display:grid;gap:4px;min-width:0}
input,select{font:16px -apple-system,BlinkMacSystemFont,Arial,sans-serif;color:#213735}
#compare{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}
article{align-self:start;background:white;border:1px solid #d3dcd6;border-top:4px solid #aebfb7;border-radius:14px;padding:18px;min-width:0;overflow-wrap:anywhere}
article:first-child{border-top-color:#146b58}
article:last-child{border-top-color:#af784a}
.next{display:block;width:100%;text-align:left;padding:12px;margin:9px 0;background:#f4f7f5}
.next b,.next small{display:block}
.next small{margin-top:5px;color:inherit}
.next b{font-size:12px;letter-spacing:.06em;text-transform:uppercase}
.fact{background:#f7f6f0;padding:12px;border-radius:7px;font-size:14px}
.muted,#scope,#foot{color:#526360;font-size:14px}
#foot{padding-top:16px}
#filter{justify-content:start;margin-bottom:14px;align-items:end}
#filter[hidden]{display:none}
.badge{font-size:13px;color:#146b58;margin:9px 0}
table{font-size:14px;border-collapse:collapse;width:100%;margin-top:12px;font-variant-numeric:tabular-nums}
td,th{padding:7px 4px;text-align:right;border-bottom:1px solid #cddbd1}
td:first-child,th:first-child{text-align:left}
#totals{overflow:auto;font-size:14px}li{margin:5px 0}ul{padding-left:20px}
@media(max-width:850px){#compare{grid-template-columns:1fr}article{padding:16px}.bar label{width:100%}#filter label:first-child{width:100%}#filter{gap:7px}nav button{font-size:14px}main{padding:15px 4vw 44px}}
"""


SCRIPT="""
'use strict';
const $=id=>document.getElementById(id);
const data=JSON.parse($('data').textContent);
const fmt=n=>n.toLocaleString('en-US');
const secs=n=>n==null?'—':n.toFixed(1)+'s';
const money=n=>'$'+n.toFixed(4);
const names=['Breadth · New','Consolidated','Adaptive'];
const add=(to,tag,txt,cls)=>{
 const el=document.createElement(tag); if(cls)el.className=cls;
 if(txt!=null)el.textContent=txt; to.append(el); return el;
};
function totals(){
 const d=data.summary, ids=['breadth','consolidated','adaptive'];
 const box=$('totals'),t=add(box,'table'), head=add(t,'tr');
 for(const h of ['Matched sources',...names])add(head,'th',h);
 for(const [title,key,convert] of [
 ['Claims','retained',fmt],['Cited observations','cited',fmt],['Questions','distinct_questions',fmt],
 ['Answer paths','paths',fmt],['Median deck ready','median_ready',secs],
 ['Median with cards in all runs','median_active',secs],['Median full request','median_request',secs],
 ['Estimated source cost','cost',money]]){
  const tr=add(t,'tr'); add(tr,'td',title);
  for(const id of ids)add(tr,'td',convert(d.sources[id][key]));
 }
 const tr=add(t,'tr');add(tr,'td','Total spend incl. incomplete calls');
 for(const id of ids)add(tr,'td',money(d.attempts[id].cost));
 add(box,'p','The first rows compare '+d.matched.length+' connections. The last row includes Personality where attempted. Adaptive ended with an incomplete Personality response. Costs cover Sol only.');
 const details=add(box,'details');add(details,'summary','Claim counts by relation');
 const t2=add(details,'table'),h=add(t2,'tr');
 for(const s of ['Sources',...names])add(h,'th',s);
 const categories=Array.from(new Set(data.distribution.flatMap(x=>Object.keys(x)))).sort();
 for(const category of categories){
   const row=add(t2,'tr');add(row,'td',category);
   for(const d of data.distribution)add(row,'td',fmt(d[category]||0));
 }
 add(details,'p','Context describes a limited premise about a record. It can help with verification even when the source says little about personal interests or habits.');
 if(data.quality){
   for(const k of ['adaptive','consolidated']){
    const a=data.quality.recall[k],u=data.quality.usefulness[k].overall;
    add(box,'p','Against '+k+' · Of 100 earlier source claims, '+a.same+' equivalent, '+a.related+' related and '+a.missing+' missing. Both AI reviewers preferred the new deck on '+u.New+' connections and the earlier deck on '+u.Prior+'. '+u.Tie+' tied, '+u.Split+' split.');
   }
   add(box,'p','These samples measure agreement with earlier claims. The blind AI rankings cannot establish how a client would respond.');
 }
 for(const b of data.blocked||[])add(box,'p',b.name+' would exceed the unchanged $2 app guard with an estimated cumulative reservation of '+money(b.cost)+'. The private test has a separate limit.');
}
let inventory=false, paths=[[],[],[]];
function render(){
 const source=data.stages[+$('source').value];
 $('filter').hidden=!inventory;
 $('compare').replaceChildren();
 $('interview').setAttribute('aria-pressed',String(!inventory));
 $('inventory').setAttribute('aria-pressed',String(inventory));
 source.runs.forEach((s,index)=>{
  const el=add($('compare'),'article');add(el,'h2',names[index]);
  if(!s){add(el,'p','Incomplete response. No claims or usable deck.');return;}
  add(el,'div',fmt(s.retained)+' claims · '+Object.keys(s.cards).length+' cards · '+money(s.cost),'small');
  add(el,'div','Ready '+secs(s.ready)+' · Full '+secs(s.seconds),'small');
  if(inventory){list(el,s);return;}
  if(!s.root){add(el,'h3','No question');add(el,'p',s.note);return;}
  const steps=paths[index];let key=s.root;
  for(const vote of steps){
   const card=s.cards[key],choice=card.choices[vote];
   add(el,'p',vote.toUpperCase()+' · '+card.question+' '+choice.changes.join(' '),'fact');
   key=choice.to;
  }
  if(steps.length){
   const back=add(el,'button','← Back');back.onclick=()=>{steps.pop();render();};
  }
  if(!key){add(el,'h3','End of stage');return;}
  const card=s.cards[key];add(el,'h3',card.question);add(el,'p',card.why);
  add(el,'p',card.claim,'badge');
  for(const [vote,choice] of Object.entries(card.choices)){
   const btn=add(el,'button',null,'next');add(btn,'b',vote);
   add(btn,'span',choice.to?s.cards[choice.to].question:'End of stage');
   add(btn,'small',choice.changes.join(' '));
   btn.onclick=()=>{steps.push(vote);render();};
  }
 });
 $('foot').textContent=inventory?'Claims reflect the simulated Yes history. Related claims can share one event. Click a subject to inspect the cited observations. Search covers the subject and its supporting or contrary evidence.':'Each column plays independently. Pick any answer to see the next question and claim effects. Later connections keep their original simulated Yes history.';
}
function list(el,s){
 const q=$('find').value.trim().toLowerCase(),r=$('relation').value,f=$('show').value;
 const visible=s.entries.filter(c=>(!r||c.relation===r)&&
   (f==='All proposals'||(f==='Retained'?!['excluded','conditional'].includes(c.status):
       f==='Consolidated'?!!c.scope:c.status===f.toLowerCase()))&&
   (!q||[c.subject,...c.support,...c.against].some(t=>t.toLowerCase().includes(q))));
 add(el,'p',fmt(visible.length)+' matching · '+fmt(s.entries.length)+' proposed','badge');
 for(const c of visible){
  const detail=add(el,'details');const label=add(detail,'summary',c.subject);
  add(label,'div','#'+c.id+' · '+c.relation+' · '+c.status+(c.scope?' · '+c.scope:''),'small');
  detail.ontoggle=()=>{
   if(!detail.open||detail.childElementCount>1)return;
   add(detail,'p',c.why||c.logic);
   add(detail,'p',c.rival||c.alternative,'muted');
   if(c.reason)add(detail,'p',c.reason,'fact');
   for(const [title,items] of [['Supporting evidence',c.support],['Contrary evidence',c.against],['Related claims',c.members]]){
    if(items?.length){add(detail,'b',title);const ul=add(detail,'ul','', 'small');for(const t of items)add(ul,'li',t);}
   }
  };
 }
}
$('scope').textContent=(data.partial?'Partial replay. ':'')+'One Sol call per stage. All three runs use the same screened inputs. Answers are simulated. No personal claims have been verified here.';
data.stages.forEach((v,i)=>$('source').add(new Option(v.name,i)));
const rels=new Set(data.stages.flatMap(s=>s.runs.flatMap(r=>r?r.entries.map(c=>c.relation):[])));
for(const v of [...rels].sort())$('relation').add(new Option(v,v));
$('source').onchange=()=>{paths=[[],[],[]];render();};
$('interview').onclick=()=>{inventory=false;render();};
$('inventory').onclick=()=>{inventory=true;render();};
$('find').oninput=render;
$('relation').onchange=$('show').onchange=render;
totals();
render();
"""


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    args=parser.parse_args()
    os.umask(0o077)
    result=build(args.partial)
    write_private(DEST/("partial-Compare.html" if args.partial else "Compare.html"),render(result))
    print({"stages":len(result["stages"]),"reviewed":"quality" in result})
