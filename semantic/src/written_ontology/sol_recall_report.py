"""Local, post-freeze comparison. This module is never imported by discovery."""
from collections import Counter
from html import escape
from urllib.parse import quote

from .sol_recall import document, load, put_dir, sha

STATUSES=("Matched","Partial","Tentative","Missed","Contradicted","Outside scope")
STAGES={"discovery":"Source readers","rescan":"Add second look","fusion":"Add cross-source ideas","revisit":"Revisit images","coverage":"Check uncited sources",
        "review":"Verify citations and scope","grouping":"Group equivalent claims",
        "edited":"Final review","final":"Full ranked list","first25":"First 25 only"}

def h(t):
    return escape(str(t),quote=True)

def checked(out):
    seal=load(out/"freeze.json")
    for name,field in [("predictions","prediction"),("audit","audit"),("claim-list","claim_list")]:
        if sha(out/(name+".json"))!=seal[field+"_sha256"]:
            raise ValueError("Seal mismatch for "+name)
    return seal

def prepare_grades(out, ref, rubric, directory, budget):
    checked(out)
    grade=directory/"grade"
    path=directory/"route"
    for target in [grade,path,directory/"budget"]:
        put_dir(target)
        document(target/"reference.json",load(ref)["self_report"])
        document(target/"rubric.txt",rubric.read_text())
    document(grade/"claims.json",load(out/"claim-list.json"))
    document(directory/"budget"/"claims.json",load(out/"claim-list.json")[:budget])
    audit=load(out/"audit.json")
    document(path/"proposals.json",{k:[v["stage"],*[
        v["original"][p] for p in ("kind","confidence","label","reason","ids")]]
        for k,v in audit["trace"].items()})
    document(path/"cards.json",{c["id"]:[c["source"],c["action"],c["date"],c["context"]]
                                 for c in load(out/"predictions.json")["evidence"]})
    return len(load(grade/"reference.json"))

def verify_grades(rows,refs,claims):
    if [r["ref_id"] for r in rows]!=[r["id"] for r in refs]:
        raise ValueError("Incorrect reference coverage or order")
    for r in rows:
        ids=r["claim_ids"]
        if (r["status"] not in STATUSES or not isinstance(ids,list) or len(set(ids))!=len(ids) or
            set(ids)-claims.keys() or not r["explanation"].strip()):
            raise ValueError("Invalid grade "+r["ref_id"])
        if r["status"] not in {"Missed","Outside scope"} and not ids:
            raise ValueError("Unsupported grade "+r["ref_id"])
        if r["status"]=="Matched" and not any(claims[i]["confidence"]=="supported" for i in ids):
            raise ValueError("No supported finding for "+r["ref_id"])

def evidence_flow(report,audit):
    """Expose each row, including records that never led to a proposal."""
    flow={c["id"]:dict(reader=[],rescan=[],fusion=[],revisit=[],coverage=[],review=[],final=[]) for c in report["evidence"]}
    for key,t in audit["trace"].items():
        stage=t["stage"] if t["stage"]!="discovery" else "reader"
        for k in t["original"]["ids"]:
            flow[k][stage].append(key)
        for k in t.get("verified",{}).get("ids",[]):
            flow[k]["review"].append(key)
    for c in report["claims"]:
        for k in c["ids"]:
            flow[k]["final"].append(c["id"])
    for k,row in flow.items():
        row["state"]=("Cited in final" if row["final"] else "Lost at final review" if row["review"] else
                      "Lost at first review" if row["reader"] or row["rescan"] or row["fusion"] or row["revisit"] or row["coverage"] else
                      "Never cited")
    return flow

def outcome(t,claims):
    if not t.get("final_id"):
        return "Rejected"
    if t["candidate"]!=claims[t["final_id"]]["draft_key"]:
        return "Grouped"
    if "downgraded" in (t["review"],t.get("editor")):
        return "Downgraded"
    if "reworded" in (t["review"],t.get("editor")):
        return "Reworded"
    return "Unchanged"

def table(head,rows):
    return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+h(t)+'</th>' for t in head)+(
        '</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(c)+'</td>'for c in row)+'</tr>'
            for row in rows)+'</tbody></table></div>')

def filters(name,options,desc):
    return (f'<div class="toolbar"><input aria-label="Search {name}" id="{name}-q" type="search" placeholder="{h(desc)}">'
        +f'<select aria-label="Filter {name}" id="{name}-sel"><option value="">All</option>'
        +''.join('<option>'+h(v)+'</option>' for v in options)
        +f'</select><span id="{name}-count" role="status"></span></div>')

def badge(s):
    return f'<span class="badge {h(s.split()[0].lower())}">{h(s)}</span>'

def box(name,item,category,title,detail):
    return (f'<details class="row {name}" id="{name}-{h(item)}" data-key="{h(category)}">'
            f'<summary>{title}</summary><div class="body">{detail}</div></details>')

def links(ids,prefix):
    return ' '.join(f'<a href="#{prefix}-{h(i)}">{h(i)}</a>' for i in ids)

def claim_links(ids,claims,path="profile.html"):
    return ' '.join(f'<a class="link" href="{path}#claim-{int(i[1:])-1}">{h(i)} · {h(claims[i]["label"])}</a>'for i in ids)

def make_report(out,base,ref,rubric,directory):
    seal=checked(out)
    if seal["inputs"]["source_seal"]!=sha(base/"predictions.json"):
        raise ValueError("Baseline changed")
    previous=load(base/"comparison.json")
    if (previous["reference_sha256"]!=sha(ref) or previous["rubric_sha256"]!=sha(rubric)
            or previous["prediction_sha256"]!=seal["inputs"]["source_seal"]):
        raise ValueError("Baseline or evaluation protocol changed")
    refs=load(ref)["self_report"]
    old=load(base/"predictions.json")
    report=load(out/"predictions.json")
    audit=load(out/"audit.json")
    current=load(directory/"grade"/"rows.json")
    budget_rows=load(directory/"budget"/"rows.json")
    routes=load(directory/"route"/"routes.json")
    claims={c["id"]:c for c in report["claims"]}
    oldclaims={c["id"]:c for c in old["claims"]}
    cards={c["id"]:c for c in report["evidence"]}
    trace=audit["trace"]
    verify_grades(current,refs,claims)
    verify_grades(budget_rows,refs,{c["id"]:c for c in report["claims"][:len(oldclaims)]})
    verify_grades(previous["rows"],refs,oldclaims)
    if [r["ref_id"] for r in routes]!=[r["id"]for r in refs]:
        raise ValueError("Missing reference trace")
    for r in routes:
        if set(r["candidates"])-trace.keys() or set(r["evidence"])-cards.keys() or not r["note"].strip():
            raise ValueError("Invalid trace "+r["ref_id"])
        for stage in ("initial","expanded"):
            if r[stage] not in STATUSES:
                raise ValueError("Unknown proposal grade")
            eligible=[trace[i] for i in r["candidates"] if stage=="expanded" or trace[i]["stage"]=="discovery"]
            if r[stage] not in ("Missed","Outside scope") and not eligible:
                raise ValueError("Proposal grade requires a related candidate "+r["ref_id"])
            if r[stage]=="Matched" and not any(t["original"]["confidence"]=="supported" for t in eligible):
                raise ValueError("Proposal grade requires support "+r["ref_id"])
    if {c["id"]:c["stable_id"] for c in old["evidence"]}!={k:v["stable_id"] for k,v in cards.items()}:
        raise ValueError("Evidence drift")
    flow=evidence_flow(report,audit)
    for f in flow.values():
        f["previous"]=[]
    for k,c in oldclaims.items():
        for i in c["ids"]:
            flow[i]["previous"].append(k)
    for f in flow.values():
        f["comparison"]=("Both runs" if f["final"] and f["previous"] else "Only this run" if f["final"]
                         else "Only previous run" if f["previous"] else "Neither run")
    mapping=load(directory/"mapping.json")
    paired=load(directory/"pair"/"relations.json")
    if [p["ref_id"] for p in paired]!=[x["ref_id"]for x,y in zip(current,previous["rows"])if x["status"]!=y["status"]]:
        raise ValueError("Incomplete consistency check")
    for p in paired:
        decoded=[]
        for random_id,relation,reason in p["relations"]:
            arm,cid=mapping[random_id]
            if relation not in {"direct","adjacent","contradiction"} or cid not in (claims if arm=="recall" else oldclaims):
                raise ValueError("Invalid consistency check")
            decoded.append([arm,cid,relation,reason])
        p["relations"]=decoded
    comparison=dict(rows=current,budget_rows=budget_rows,reference_sha256=sha(ref),rubric_sha256=sha(rubric),
        routes=routes,paired=paired,baseline=previous["rows"],prediction_sha256=seal["prediction_sha256"])
    document(out/"comparison.json",comparison)
    document(out/"evidence-flow.json",flow)
    html=render(report,old,comparison,audit,flow,"../"+quote(base.name,safe=""))
    document(out/"index.html",html)
    return dict(Counter(r["status"] for r in current))


def render(report,old,comparison,audit,flow,base):
    cards={c["id"]:c for c in report["evidence"]}
    claims={c["id"]:c for c in report["claims"]}
    prior={c["id"]:c for c in old["claims"]}
    trace=audit["trace"]
    current=comparison["rows"]
    before=comparison["baseline"]
    routes=comparison["routes"]
    oldpath=base+"/index.html"
    counts=audit["counts"]
    sources=Counter(c["source"] for c in cards.values())
    prior_ids={i for row in prior.values() for i in row["ids"]}
    prior_used=Counter(c["source"] for c in old["evidence"] if c["id"] in prior_ids)
    statuses=[Counter(r["status"] for r in g)for g in (before,current)]
    budget_status=Counter(r["status"] for r in comparison["budget_rows"])
    initial=Counter(r["initial"] for r in routes)
    expanded=Counter(r["expanded"] for r in routes)
    measures=["Matched","Partial","Tentative","Missed","Contradicted"]
    stage_table=[]
    n=0
    for s,label in STAGES.items():
        w=counts[s]
        diff=w["claims"]-n
        stage_table.append([h(label),w["claims"],f'{diff:+d}' if n else '–',w["supported"],w["tentative"],w["cited"],w["groups"]])
        n=w["claims"]
    source_table=[[h(s.replace("_"," ")),sources[s],prior_used[s],
                   *[counts[stage]["sources"].get(s,0) for stage in ("discovery","rescan","fusion","revisit","coverage","final")]]
                  for s in sorted(sources,key=sources.get,reverse=True)]
    states=Counter(r["state"]for r in flow.values())
    turnover=Counter(r["comparison"]for r in flow.values())
    paired={p["ref_id"]:p for p in comparison["paired"]}
    check_rows=[]
    for a,b in zip(before,current):
        check=paired.get(b["ref_id"])
        if not check:
            continue
        direct={arm for arm,_,relation,_ in check["relations"] if relation=="direct"}
        if direct=={"recall"}:
            verdict="New direct attribution"
        elif direct=={"base","recall"}:
            verdict="Direct in both lists"
        elif direct=={"base"}:
            verdict="Previously direct"
        else:
            verdict="Related clues only"
        check_rows.append(f'<li><a href="#ref-{h(b["ref_id"])}">{h(b["label"])}</a>'
                          f'<br><b>{verdict}.</b> {h(check["boundary"])}</li>')
    types=Counter(c["kind"]for c in claims.values())
    outcomes=Counter(outcome(t,claims)for t in trace.values())
    prior_types=Counter(c["kind"]for c in prior.values())
    old_budget=len(prior)
    def reach(rows,budget):
        return sum(bool(r["claim_ids"]) and r["status"] in ("Matched","Partial","Tentative") and
                   any(int(i[1:])<=budget for i in r["claim_ids"]) for r in rows)
    def action_link(c):
        return f'<a class="link" href="#audit-{h(c)}">{h(c)} · {h(trace[c]["original"]["label"])}</a>'
    refs=[]
    for a,b,r,limited in zip(before,current,routes,comparison["budget_rows"]):
        route=' '.join(action_link(k)for k in r["candidates"]) or "No related proposal identified."
        category=b["status"]
        title=f'<b>{h(b["label"])}</b> <span class="pair">{badge(a["status"])} → {badge(category)}</span>'
        detail=(f'<p>{h(a.get("reference",""))}</p><h4>Previous run</h4><p>{h(a["explanation"])}</p>{claim_links(a["claim_ids"],prior,oldpath)}'
                f'<h4>Only the first {len(prior)} new findings · {h(limited["status"])}</h4><p>{h(limited["explanation"])}</p>{claim_links(limited["claim_ids"],claims)}'
                f'<h4>Recall run</h4><p>{h(b["explanation"])}</p>{claim_links(b["claim_ids"],claims)}'
                f'<h4>Evidence and original proposals</h4><p>Initial {badge(r["initial"])} → with extra passes {badge(r["expanded"])}</p><p>{h(r["note"])}</p>{route}'
                f'<p>{links(r["evidence"],"card")}</p>')
        if b["ref_id"] in paired:
            p=paired[b["ref_id"]]
            detail+='<h4>Consistency check on shuffled claims</h4><p>'+h(p["boundary"])+'</p>'
            for arm,cid,relation,reason in sorted(p["relations"]):
                label="Previous" if arm=="base" else "Recall"
                link=claim_links([cid],prior,oldpath) if arm=="base" else claim_links([cid],claims)
                detail+=f'<p>{label} · {h(relation)} {link} {h(reason)}</p>'
        refs.append(box("ref",b["ref_id"],category,title,detail))
    proposals=[]
    for k,t in sorted(trace.items(),key=lambda kv:(kv[1].get("rank",100000),kv[0])):
        state=outcome(t,claims)
        c=t["original"]
        cid=t.get("final_id")
        pointer=claim_links([cid],claims) if cid else "No final claim"
        title=f'<small>{h(k)}</small> <b>{h(c["label"])}</b> {badge(state)}'
        detail=(f'<p>{h(c["kind"])} · {h(c["confidence"])} · {h(c["reason"])}</p>'
                f'<p>{links(c["ids"],"card")}</p><h4>Review</h4>')
        for node in (t,audit["editor"].get(t["target"])):
            if node is None:
                continue
            if node["review"]!="kept":
                detail+=f'<p>{h(node["review"].capitalize())} · {h(node["why"])}</p>'
                if node.get("verified"):
                    changed=node["verified"]
                    detail+=f'<p>{h(changed["label"])} · {h(changed["reason"])}<br>{links(changed["ids"],"card")}</p>'
            if node["target"] and node["target"]!=node["candidate"]:
                detail+=f'<p>Grouped with {action_link(node["target"])}</p>'
        proposals.append(box("audit",k,state,title,detail+pointer))
    evidence=[]
    for k,c in cards.items():
        f=flow[k]
        caption=c["context"]
        title=(f'<small>{h(k)} · {h(c["source"].replace("_"," "))} · {h(c["action"])}</small> '
               f'<b>{h(caption[:85])}{"…" if len(caption)>85 else ""}</b> {badge(f["state"])}')
        detail=(f'<p>{h(c.get("date") or "Undated")} · {h(c["event"] or "No event group")}</p>'
                f'<p>{h(caption)}</p>')
        if c.get("photo"):
            detail+=f'<a href="photos/{quote(k,safe="")}.jpg">Open source image</a>'
        detail+='<p>'+(' '.join(action_link(i)for i in f["reader"]+f["rescan"]+f["fusion"]+f["revisit"]+f["coverage"]) or "No proposal cites this record.")+'</p>'
        detail+=f'<p>{h(f["comparison"])}</p>'+claim_links(f["final"],claims)
        if f["previous"]:
            detail+='<h4>Previous findings</h4>'+claim_links(f["previous"],prior,oldpath)
        evidence.append(box("card",k,f["state"],title,detail))
    n_photo=sum(bool(c.get("photo"))for c in cards.values())
    n_obs=sum(bool(c.get("photo")) and not c["context"].startswith("No distinct observation retained")for c in cards.values())
    diff_counts=[("Previous",before,prior,prior_types),("Recall",current,claims,types)]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'">
<title>Written · Recall review</title><style>{CSS}</style></head>
<body><main><header><strong>Written</strong><span>Private · Offline review</span>
<a href="profile.html">Full profile ↗</a></header>
<nav><a href="#results">Results</a><a href="#stages">Stages</a><a href="#reference">Reference</a>
<a href="#candidates">Proposals</a><a href="#records">Evidence</a></nav>
<section id="results"><div class="eyebrow">{h(report["model"])} · One participant · Same snapshot</div>
<h1>What survived the pipeline?</h1>
<p class="lead">{statuses[1]['Matched']} of {len(current)} reference items matched in full, compared with {statuses[0]['Matched']} previously.
Another {statuses[1]['Partial']} matched in part. Each row below links the private reference to the claims, original proposals and source evidence.</p>
<p><a class="button" href="profile.html">Explore all {len(claims)} findings →</a> <a href="{oldpath}">Previous profile</a></p>
{table(["Run",*measures],[[name,*[score[m] for m in measures]] for name,score in [
    ("Previous",statuses[0]),(f"Recall · first {old_budget}",budget_status),("Recall · all",statuses[1])]])}
<p>The middle row comes from a separate grader who received only the first {old_budget} new findings, matching the length of the earlier list. No grader saw another grader’s verdicts. A disagreement can reflect judgment as well as ranking.</p>
<h3>What changed in the grades?</h3>
<p>A reviewer checked the changed items against shuffled claims from both profiles with run labels removed. A direct attribution can still be tentative or cover only one part of a reference. The check below leaves the recorded grades unchanged.</p>
<ul class="changes">{''.join(check_rows)}</ul>
{table(["Run","Interests","Experiences","Patterns","Supported","Tentative","Total"],
    [[name,tc["interest"],tc["experience"],tc["pattern"],sum(c["confidence"]=="supported" for c in inv.values()),
       sum(c["confidence"]=="tentative" for c in inv.values()),len(inv)]for name,_,inv,tc in diff_counts])}
<h3>What a reader sees first</h3>
{table(["References with a cited finding","First 25",f"First {old_budget}","Full inventory"],
       [[name,reach(rows,25),reach(rows,old_budget),reach(rows,len(inv))]for name,rows,inv,_ in diff_counts])}
<p>This is a visibility check using each grader’s cited findings. One visible citation can be only part of a match. It does not regrade a shorter list.</p>
<p>The original rubric and an incomplete private reference were used after freezing. Individual reviewers may differ. Unlisted findings remain unjudged. These numbers cannot measure precision or predict results for other people.</p></section>
<section id="stages"><h2>Where information changed</h2>
<p>{len(cards):,} records entered. {n_photo:,} were actual images. The readers inspected contact sheets and OCR, keeping a note for {n_photo-audit["jobs"]["revisit"]["received"]:,} images initially. A separate visual review recovered {audit["jobs"]["revisit"]["recovered"]:,} more. {n_photo-n_obs:,} images had no retained note. The text passes ran independently of this revisit and saw only the initial notes.</p>
{table(["Stage","Claims","Change","Supported","Tentative","Records cited","Known groups"],stage_table)}
<p>The second look used records cited at most once by the source readers. The independent cross-source pass received the full evidence inventory. These two passes are added in sequence here for accounting. A final discovery pass examined every record from sources still without a citation. Grouping keeps the original interpretations and combines their citations. Ranking removes zero findings. The last row only simulates a short screen.</p>
<p>{" · ".join(str(outcomes[i])+" "+i.lower() for i in ("Unchanged","Reworded","Downgraded","Grouped","Rejected"))}. Each proposal is counted once, with grouping or rejection taking precedence over wording changes.</p>
<h3>Reference coverage before and after review</h3>
{table(["Proposal set",*measures],[[name,*[score[m] for m in measures]] for name,score in [
    ("Source readers",initial),("All proposals",expanded),("Final inventory",statuses[1])]])}
<p>A retrospective reader graded the original proposals separately from the final inventory. A grade change can reflect reviewer judgment. The proposal log below shows actual edits and removals.</p>
<h3>Records cited by source</h3>
<p>Both runs cited {turnover["Both runs"]:,} of the same records. The new list added {turnover["Only this run"]:,} citations to previously unused records and stopped citing {turnover["Only previous run"]:,} previously used records. Search the evidence section for “only previous run” to inspect them.</p>
{table(["Source","Input","Prior final","First pass","+ Second look","+ Cross-source","+ Images","+ Uncited sources","New final"],source_table)}
<p>{states["Never cited"]:,} records were never cited. Repeated rows, duplicate imports and background details may add no new information. A missing citation alone is insufficient to establish a missed interest. Evidence groups approximate independent occasions. Unknown dates and mirrored records limit that count.</p></section>
<section id="reference"><h2>Private reference</h2><p>Previous grade → new grade. Expand a row to inspect the comparison. A separate reviewer checked the {len(paired)} changed items against shuffled findings with run identity removed. Direct means a requested component was attributed to you, while adjacent means the finding describes a related subject or a different action. This check leaves the original grades intact.</p>
{filters("ref",STATUSES,"Find a reference or claim")}{''.join(refs)}</section>
<section id="candidates"><h2>All {len(trace):,} proposals</h2>
<p>Each entry retains its original wording, evidence, review decisions and final destination. Search by label, source reader, candidate key or citation ID.</p>
{filters("audit",sorted(outcomes),"Search proposals or citations")}{''.join(proposals)}</section>
<section id="records"><h2>All {len(flow):,} evidence records</h2>
<p>Follow any evidence ID forward to the hypotheses and findings that cite it. Source photos open locally.</p>
{filters("card",sorted(states),"Search records, dates or IDs")}{''.join(evidence)}</section>
<footer><a href="freeze.json">Freeze receipt</a> · <a href="audit.json">Review decisions</a> · <a href="evidence-flow.json">Evidence paths</a> · <a href="comparison.json">Reference comparison</a></footer>
</main><script>{JS}</script></body></html>"""


CSS="""
:root{font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#1c3430;background:#f6f6f0}
*{box-sizing:border-box}body{margin:0}main{max-width:1120px;padding:0 clamp(16px,4vw,52px);margin:auto}
a{color:#006c62;text-underline-offset:3px}header,nav,.toolbar,.pair,summary{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{padding:18px 0}header strong{font:700 1.7rem Georgia}header span{margin-right:auto;color:#526860}
nav{border-block:1px solid #cbd5cf;padding:12px 0;font-weight:600;gap:10px 22px}nav a{text-decoration:none}
h1,h2{font:normal clamp(2rem,4.5vw,3.5rem)/1.08 Georgia;letter-spacing:-.035em;margin:.4em 0}
h2{font-size:clamp(1.8rem,3vw,2.45rem)}h3{margin-top:1.8em}h4{margin:1rem 0 .3rem}
section{margin:42px 0;scroll-margin:24px}.eyebrow,small,footer,.toolbar span{font-size:.84rem;color:#526860}
.changes{padding:0;display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(min(100%,375px),1fr))}
.changes li{list-style:none;background:white;border:1px solid #dce3dd;padding:16px;border-radius:10px}
.changes a{display:inline-block;margin-bottom:5px;font-weight:600}
.eyebrow{font-weight:650;letter-spacing:.08em;text-transform:uppercase}.lead{font-size:1.14rem}
p{max-width:85ch;margin:.65rem 0 1rem}footer{margin:40px auto;padding:18px 0;border-top:1px solid #cbd5cf}
.button,.link{display:inline-block;padding:8px 12px;background:#e0efe8;color:#135f55;border-radius:7px;text-decoration:none;margin:2px 5px 4px 0}
.button{padding:12px 18px;background:#11534a;color:white;margin-right:14px}.link{font-size:.9rem}
.scroll{overflow:auto;margin:18px 0}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right;font-size:.93rem;font-variant-numeric:tabular-nums}
th,td{padding:10px;border-bottom:1px solid #dde3dd}th:first-child,td:first-child{text-align:left}
th{font-weight:550;color:#38584d;background:#e7ede7}td{background:#fff}td:first-child{font-weight:550}
.toolbar{margin:12px 0;position:sticky;top:0;z-index:2;background:#f6f6f0;padding:8px 0}
input,select{min-width:0;border:1px solid #b7c4be;background:white;color:inherit;font:inherit;border-radius:7px;padding:9px}
input{flex:1 1 230px}select{max-width:100%}details{background:white;border:1px solid #dce3dd;border-radius:10px;margin:6px 0;overflow-wrap:anywhere;scroll-margin-top:145px;content-visibility:auto;contain-intrinsic-size:auto 63px}
details:target{border-color:#00786d}summary{cursor:pointer;list-style:none;padding:14px}summary::-webkit-details-marker{display:none}
summary:before{content:"+";color:#167763;font-size:1.25rem}details[open]>summary:before{content:"−"}
summary b{flex:1 1 225px;font-weight:550}.body{padding:0 20px 18px}.body>p a{display:inline-block}
.badge{font-size:.79rem;border-radius:5px;padding:3px 8px;background:#eef0ee;color:#38534b}
.matched,.cited,.unchanged{color:#0a6048;background:#dcf0e6}.partial,.downgraded,.tentative{color:#794400;background:#ffefd0}
.rejected,.contradicted,.lost,.missed{color:#94372e;background:#f9e6df}
[hidden]{display:none !important}@media(max-width:550px){.toolbar{gap:6px}header span{display:none}header{justify-content:space-between}
summary{gap:6px 10px;padding:11px}summary small{width:85%}summary b{flex-basis:77%}.pair{margin-left:20px}
details{contain-intrinsic-size:auto 120px}.toolbar span{font-size:.77rem}}
"""
JS="""
const groups = {};
for (const name of ['ref','audit','card']) {
  const rows = Array.from(document.querySelectorAll('.row.'+name));
  const q = document.getElementById(name+'-q'), sel = document.getElementById(name+'-sel');
  const count = document.getElementById(name+'-count');
  const norm = t => t.normalize('NFKC').toLowerCase();
  const cache = new WeakMap();
  const update = () => {
    let total = 0;
    const token = norm(q.value.trim());
    for (const r of rows) {
      if (token && !cache.has(r)) cache.set(r,norm(r.id+' '+r.textContent));
      r.hidden = !!((sel.value && sel.value!==r.dataset.key) || (token && !cache.get(r).includes(token)));
      if (!r.hidden) total++;
    }
    count.textContent = total+' of '+rows.length;
  };
  q.addEventListener('input',update);
  sel.addEventListener('change',update);
  groups[name]=()=>{q.value='';sel.value='';update()};
  update();
}
function reveal(){
  const id=location.hash.slice(1), row=document.getElementById(id);
  if(!row || row.tagName!=='DETAILS')return;
  if(row.hidden)groups[id.split('-')[0]]();
  row.open=true;
  requestAnimationFrame(()=>row.scrollIntoView({block:'start'}));
}
window.addEventListener('hashchange',reveal);
document.addEventListener('click',e=>{if(e.target.hash && e.target.hash===location.hash) setTimeout(reveal,0)});
reveal();
"""
