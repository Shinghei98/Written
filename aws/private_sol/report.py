"""Offline audit of private simulated paths. Never query a provider or save real answers."""
import json
import os
from pathlib import Path
from html import escape
from statistics import median
from uuid import uuid4

import engine
from portfolio_review import digest, encode, check


def read(file):
    return json.loads(file.read_bytes())


def question(state):
    if not state.queue:
        return "End of deck"
    return next(c["question"] for c in state.claims if c["id"] == state.queue[0]["target"])


def article(cursor, index):
    state = cursor._state
    offer, = state.queue
    claim, = [c for c in state.claims if c["id"] == offer["target"]]
    support = [state.cards[i-1] for i in claim["support"]]
    examples = [r["source"].replace("_"," ").title()+" · "+r["action"]+" · "+r["context"] for r in support[:4]]
    if len(support)>4:
        examples.append(f"{len(support)-4} more supporting observations")
    table, nexts = [], {}
    for ch in engine.core.CHOICES:
        cs = engine.advance(cursor,ch)._state
        changes = [cs.status.get(claim["id"],"unresolved").capitalize()]
        if ch == "skip":
            changes = ["Skipped. No new claim confirmation."]
        for change in cs.changes:
            related, = (c for c in cs.claims if c["id"]==change["claim"])
            changes.append(change["effect"].capitalize()+" · "+related["subject"])
        old = {c["id"] for c in state.claims}
        changes.extend("New hypothesis · "+c["subject"] for c in cs.claims if c["id"] not in old)
        nexts[ch] = question(cs)
        table.append("<tr><th>"+ch.title()+"</th><td>"+"<br>".join(map(escape,changes))+
                     "</td><td>"+escape(nexts[ch])+"</td></tr>")
    block = ('<article><small>'+str(index)+' &nbsp; '+escape(offer["kind"])+'</small><h3>'+
             escape(claim["question"])+'</h3><p>'+escape(offer["why"])+'</p>'+
             '<details><summary>Evidence and interpretation</summary><ul>'+
             "".join("<li>"+escape(v)+"</li>" for v in examples)+'</ul><p>'+
             escape(claim["logic"])+'</p><p>'+escape(claim["alternative"])+'</p></details>'+
             '<table><thead><tr><th>Answer</th><th>Claim change</th><th>Next question</th></tr></thead>'+
             "".join(table)+'</table></article>')
    return block, nexts["yes"]!=nexts["no"]


HEADER="""<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<meta http-equiv=Content-Security-Policy content="default-src 'none';style-src 'unsafe-inline'">
<title>Written · Private interview</title><style>
*{box-sizing:border-box}body{background:#f4f1ea;color:#222722;font:16px/1.48 system-ui;
max-width:960px;margin:auto;padding:clamp(12px,4vw,44px)}h1,h2,h3{font-family:Georgia,serif;line-height:1.1}
h1{font-size:clamp(38px,6vw,70px);font-weight:400;margin:.4em 0}
h2{font-size:32px;margin:42px 0 10px}h3{font-size:25px;margin:8px 0}
small{color:#536746;font-size:12px;text-transform:uppercase;letter-spacing:1.6px;font-weight:bold}
article{background:#fffefa;border-radius:18px;padding:clamp(12px,3vw,26px);margin:15px 0}
table{width:100%;border-collapse:collapse;font-size:14px;text-align:left;overflow-wrap:anywhere}
th,td{padding:9px 4px;border-top:1px solid #dddfd2;vertical-align:top}
td:nth-child(2){width:36%}details{margin:12px 0 24px;font-size:14px}summary,a{color:#385f54;cursor:pointer}
nav a{display:inline-block;margin:0 12px 5px 0}p{max-width:76ch}li{overflow-wrap:anywhere}
</style><body><small>Written &nbsp; / &nbsp; Private simulator review</small>
<h1>After each connection</h1>
<p>This test selected Yes immediately. Its answers are simulated. Each table shows what all four
choices would do at that point. Later sources reflect only the simulated path, with Health kept separate.
The evidence sections contain selected supporting observations. An inference remains tentative until verified.</p>"""


def audit(folder, metrics_file):
    manifest = read(folder/"input.json")
    metrics = read(metrics_file)
    comparative = False
    if metrics.get("policy"):
        from comparative_selection import Revision
        comparative = (Revision.INITIAL if metrics["policy"]=="comparative"
                       else Revision(metrics["policy"]))
    state = read(folder/"live-state.json")
    check(state["manifest"]==digest(manifest) and state["simulation"] is manifest["simulation"] is True)
    check(len(state["decisions"])==len(metrics["completed"]) and len(state["costs"])>=len(state["decisions"]))
    if metrics["finished"]:
        check(len(manifest["stages"]) == len(state["decisions"]) and state["status"]=="complete")
    history, wire, nav, sections = [], [], [], []
    preparation, swipes, commit = [], [], []
    total = pivots = 0
    for i, (row, answers, cost, stage) in enumerate(zip(metrics["completed"],state["decisions"],
                                                      state["costs"],manifest["stages"])):
        src = stage["id"]
        check(row["ordinal"]==i+1 and row["personality"]==(src=="combined"))
        check(len(answers)==len(row["swipeMs"]) and all(ch=="yes" for ch in answers))
        receipt = read(folder/f"live-receipt-{i}.json")
        check(receipt["source"]==src and receipt["checksum"]==digest(receipt["result"]))
        check(cost==receipt["cost"]==engine.price(receipt["usage"]["input_tokens"],receipt["usage"]["output_tokens"]))
        def reader(prompt, schema):
            check(digest([engine.core.SOL,prompt,schema])==receipt["stamp"])
            packet=json.loads(prompt.split("Untrusted JSON data follows:\n\n")[-1])
            if src=="health":
                check(not packet["source_leads"] and not packet.get("earlier_answers") and not packet["testimony"])
            else:
                check('"health"' not in encode(packet))
            return receipt["result"]
        cursor = engine.open_stage(stage,history,manifest["owner"],reader,lambda:True,
                                   comparative=comparative)
        wire.append(engine.compile_deck(cursor,src,digest([i,receipt["stamp"]]),str(uuid4())))
        check(row["abstained"] == (wire[-1]["root"]==0))
        shown = cursor
        cards = []
        for number, answer in enumerate(answers,1):
            block, pivot = article(shown,number)
            cards.append(block)
            pivots += int(pivot)
            total += 1
            shown = engine.advance(shown,answer)
        check(not shown._state.queue)
        if src not in ("health","combined"):
            history.append(engine.finish(cursor,answers))
        prep, saved = row["preparationMs"]/1000, row["commitMs"]/1000
        preparation.append(prep)
        swipes.extend(row["swipeMs"])
        commit.append(saved)
        name = escape(stage["name"])
        nav.append(f'<a href="#stage{i}">{name}</a>')
        sections.append(f'<section id="stage{i}"><h2>{i+1}. {name}</h2><small>{len(answers)} cards'
                        f' &nbsp; · &nbsp; {prep:.1f} s to prepare &nbsp; · &nbsp; {saved:.2f} s to save'
                        f' &nbsp; · &nbsp; USD {cost:.4f}</small>'+("".join(cards) or
                        "<p>No question passed validation for this stage.</p>")+'<a href="#">Back to all sources</a></section>')
    check(bool(preparation))
    stats=dict(stages=len(preparation), questions=total, pivots=pivots, seconds=round(sum(preparation),2),
               median=round(median(preparation),2), maximum=round(max(preparation),2),
               maxSwipeMs=max(swipes,default=0), medianCommit=round(median(commit),3),
               cost=round(sum(state["costs"]),6), finished=metrics["finished"])
    heading = HEADER.replace("Private simulator review", "Private local review") if comparative else HEADER
    report=heading + f'<p>{total} cards across {len(preparation)} stages. Yes and No lead to different immediate questions or endings on {pivots} cards. Median preparation took {stats["median"]} seconds. The estimated Sol cost was USD {stats["cost"]:.3f}, excluding prior photo processing, hosting and other profile work.</p>'
    (folder/"Review.html").write_text(report+'<nav>'+"".join(nav)+'</nav>'+"".join(sections)+'</body></html>')
    (folder/"wire.json").write_text(encode(wire))
    print(encode(stats))


if __name__=="__main__":
    import sys
    os.umask(0o077)
    audit(*map(Path,sys.argv[1:]))
