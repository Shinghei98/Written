"""Read-only reconstruction and report export. Does not call a model or read a key."""
import argparse
from collections import Counter
from copy import deepcopy
import csv
from html import escape
from io import StringIO
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from discovery_run import (DEST, simulate, save, read, check, checked, digest, engine, encode,
                           observation_rows, policy, POLICY)
from discovery_report import render, write_private, routes


def _describe(value):
    if isinstance(value,dict):
        return " · ".join(f"{k.replace('_',' ')} = {_describe(v)}" for k,v in value.items())
    if isinstance(value,list):
        return " · ".join(map(_describe,value))
    return str(value)


def _answers(cursor, original, nodes):
    """Store the effect as well as navigation. Never merge unequal effects."""
    table={}
    intern={}
    rendered=[]
    def visit(cur,key):
        st=cur._state
        if not key:
            check(not st.queue)
            return 0
        offer,=st.queue
        n=offer["target"]
        row=nodes[key]
        claims={c["id"]:c for c in st.claims}
        check(row["question"]==claims[n]["question"] and row["why"]==offer["why"]
              and row["kind"]==offer["kind"])
        links,changes={},{}
        for choice in engine.core.CHOICES:
            nxt=engine.advance(cur,choice)
            after=nxt._state
            updates=["Skipped. No new testimony." if choice=="skip" else
                     "This exact proposition · "+after.status[n]]
            for update in after.changes:
                k=update["claim"]
                related=next(c for c in after.claims if c["id"]==k)
                prior=st.status.get(k,"unresolved")
                current=after.status[k]
                effect=f"still {current}" if prior==current else f"{prior} → {current}"
                updates.append(f"#{k} {related['subject']} ({related['relation']}) · {effect}. {update['why']}")
            for claim in after.claims:
                if claim["id"] not in claims:
                    updates.append(f"New hypothesis #{claim['id']} · {claim['subject']} ({claim['relation']})")
            changes[choice]=updates
            links[choice]=visit(nxt,row["next"][choice])
        token=(key,n,encode(changes),encode(links))
        if token not in intern:
            idx=len(rendered)+1
            intern[token]=idx
            rendered.append(dict(row,id=idx,next=links))
            table[idx]=dict(id=idx,claim=n,answers=changes)
        return intern[token]
    start=visit(cursor, original["root"])
    return dict(root=start,nodes=rendered),list(table.values())


def make_stage(stage,receipt,first,settled,wire,coverage):
    state=settled._state
    plan=first._plan
    visible={c["id"]:c for c in state.claims}
    checks=receipt["result"]
    records={idx:f"Row {idx} · {src.replace('_',' ').title()} · {action} · {_describe(content)}"
             + (f" · Event {group}" if group is not None else "")
             for idx,src,action,_,content,group in observation_rows.rows(state.cards)}
    def cite(index):
        return records.get(index,f"Unresolved observation reference {index}")
    answers={a["id"]:a for a in (*state.earlier,*state.history[:state.inherited_answers])}
    def earlier(index):
        if index not in answers:
            return f"Unresolved answer reference {index}"
        a=answers[index]
        return f"Earlier simulated answer {index} · {a['question']} · {a['answer']}"
    nodes={c["id"]:c for c in wire["nodes"]}
    graph,effects=_answers(first,wire,nodes)
    asked={a["claim"] for a in effects}
    counts=Counter(c["id"] for c in checks["claims"])
    targets=Counter(o["target"] for o in checks["options"])
    options={}
    unbound=[]
    for o in checks["options"]:
        target=o["target"]
        if target>0 and counts[target]==1 and targets[target]==1:
            options[target]=o
        else:
            unbound.append(dict(target=target,question=o["question"]))
    claims=[]
    for i,c in enumerate(checks["claims"],1):
        n=c["id"]
        option=options.get(n,{})
        reason=plan.exclusions.get(n,"")
        if reason:
            status="excluded"
        elif n not in visible:
            status="conditional"
        else:
            status=state.status.get(n,"unresolved")
        if n in plan.card_issues:
            reason+=(" · " if reason else "")+"Card withheld · "+plan.card_issues[n]
        if option.get("requires"):
            reason+=(" · " if reason else "")+"Requires Yes or Favourite on "+", ".join(
                f"#{j}" for j in option["requires"])
        if n in options and n not in asked and not reason:
            reason="Proposed card was outside the selected routes."
        # Duplicate numeric IDs have no binding. Show all excluded proposals
        # separately using local negative IDs, never as playable claims.
        cid=n if n>0 and counts[n]==1 else -i
        if n!=cid:
            reason=f"Invalid model ID {n}. "+reason
        claims.append(dict(id=cid,subject=c["subject"],form=c["form"],relation=c["relation"],
            logic=c["logic"],alternative=c["alternative"],status=status,reason=reason,
            question=option.get("question",""),support=[cite(r) for r in c["support"]]+
                     [earlier(k) for k in c["testimony"]],against=[cite(r) for r in c["against"]]))
    check(len(visible)==sum(c["status"] not in ("conditional","excluded") for c in claims))
    return dict(source=stage["id"],name=stage["name"],observations=len(records),
                seconds=receipt["seconds"],cost=receipt["cost"],wire=graph,effects=effects,
                claims=claims,retained=len(visible),note=checks["note"],coverage=coverage,
                unbound=unbound)

def _csv(data):
    def cell(value):
        value=str(value)
        if value.lstrip().startswith(("=","+","-","@")):
            return "'"+value
        return value
    target=StringIO(newline="")
    writer=csv.writer(target)
    writer.writerow(["Stage","Claim number","Subject","Type","Form","Status on simulated Yes",
                     "Question offered on any branch","Evidence and interpretation","Rival explanation",
                     "Support","Counterevidence","Notes","Proposed question outside playable deck"])
    for stage in data["stages"]:
        offered={e["claim"] for e in stage["effects"]}
        for c in stage["claims"]:
            writer.writerow(map(cell,[stage["name"],c["id"],c["subject"],c["relation"],
                c["form"],c["status"],c["question"] if c["id"] in offered else "",
                c["logic"],c["alternative"],"\n".join(c["support"]),"\n".join(c["against"]),c["reason"],
                "" if c["id"] in offered else c["question"]]))
    return "\ufeff"+target.getvalue()


def _catalogue(data):
    """Plain Markdown alternative with every proposed claim and both kinds of card."""
    def show(x):
        return escape(" ".join(str(x).split()),quote=False).replace("|","&#124;").replace("[","&#91;")
    stages=data["stages"]
    lines=["# Private interview · Source by source","",
           "All answers are simulated Yes votes. Each stage received the available earlier "
           "context. Health remained separate. The report counts hypotheses per stage, "
           "so the same subject can appear again with new evidence.","",
           "| Stage | Proposed | Retained on Yes | Yes path | All reachable cards | Request | Est. Sol cost |",
           "|---|---:|---:|---:|---:|---:|---:|"]
    details=[]
    if data.get("recheck"):
        lines[0:1]=["# Offline validation replay","",
                    "Each stage reuses its original Sol response and original earlier answers. "
                    "Changes in this replay did not reach later requests. Times and cost belong "
                    "to the original run. This replay made no API calls."]
    for i,s in enumerate(stages,1):
        graph=s["wire"]
        nodes={q["id"]:q for q in graph["nodes"]}
        path,others,_=routes(graph,nodes)
        ids=path+[key for key in others if key not in path]
        labels={n:f"Q{j}" if j<=len(path) else f"B{j-len(path)}" for j,n in enumerate(ids,1)}
        lines.append(f'| {i}. {show(s["name"])} | {len(s["claims"])} | {s["retained"]} | '
                     f'{len(path)} | {len(nodes)} | {s["seconds"]:.1f} s | ${s["cost"]:.4f} |')
        details.extend([f'## {i}. {show(s["name"])}',""])
        if s["source"]=="health":
            details.extend(["Private fitness review. These records and answers stay out of other stages.",""])
        if s["note"]:
            details.extend(["**Sol’s note before validation** · "+show(s["note"]),""])
        if nodes:
            details+=["Q follows the simulated path. B is an alternative. A dash ends the stage.","",
                      "| Card | Question | Yes | No | Skip | Favourite |","|---|---|---|---|---|---|"]
            for n in ids:
                q=nodes[n]
                dest=" | ".join(labels.get(q["next"][v],"—") for v in engine.core.CHOICES)
                details.append(f'| {labels[n]} | {show(q["question"])} | {dest} |')
            details.append("")
        else:
            details.extend(["No card was selected.",""])
        offered={e["claim"] for e in s["effects"]}
        withheld=[c for c in s["claims"] if c["question"] and c["id"] not in offered]
        if s.get("unbound"):
            details+=["**Unplayable proposals with missing or ambiguous targets**",""]
            for o in s["unbound"]:
                details.append(f'- Target {o["target"]} · {show(o["question"])}')
            details.append("")
        if withheld:
            details+=["**Proposed questions outside the playable deck**",""]
            for c in withheld:
                details.append(f'- Claim {c["id"]} · {show(c["question"])} — {show(c["reason"])}')
            details.append("")
        if s["claims"]:
            details.extend(["| # | Subject | Relation | What Sol inferred | Simulated status |",
                            "|---:|---|---|---|---|"])
            for c in s["claims"]:
                details.append("| "+" | ".join(show(c[k]) for k in ("id","subject","relation","logic","status"))+" |")
            details.append("")
        else:
            details.extend(["No claim was proposed.",""])
    return "\n".join(lines+[""]+details)


def _verify_spending(results,stats):
    # Match the runner's sequential spend ledger exactly. Python 3.12
    # sum() on floats uses a different rounding algorithm.
    spent=0.
    for (_,receipt,_,_,wire),row in zip(results,stats["completed"],strict=True):
        check(receipt["source"]==row["source"]==wire["source"] and
              receipt["usage"]==row["usage"] and receipt["cost"]==row["cost"])
        spent+=receipt["cost"]
    check(spent==stats["cost"])


def _recheck(manifest,results,*,revision=POLICY):
    """Apply a later validator to identical stage inputs without cascading edits.

    Never enter the paid path. Only the original settled history is eligible
    to reconstruct subsequent calls. These decks have no deliverable tickets.
    """
    history=[]
    for stage,r,_,original,_ in results:
        source=stage["id"]
        seen=[]
        def frozen(prompt,schema):
            check(not seen)
            seen.append(source)
            return checked(r,source,digest([engine.core.SOL,prompt,schema]))
        first=engine.open_stage(deepcopy(stage),[] if source=="health" else history,
                                manifest["owner"],frozen,lambda:True,comparative=revision)
        check(seen==[source])
        wire=engine.compile_deck(first,source,"offline","offline")
        cur=first
        votes=[]
        while cur.offers():
            votes.append("yes")
            cur=engine.advance(cur,"yes")
        yield stage,r,first,engine.finish(first,votes),wire
        if source not in ("health","combined"):
            history.append(original)


def export(*,partial=False,recheck=False):
    m=read(DEST/"input.json")
    cov=read(DEST/"coverage.json")
    results=simulate(m,"replay",partial=partial)
    check(results)
    if not partial:
        stats=read(DEST/"metrics.json")
        check(stats["finished"] and digest(m)==stats["manifest"] and
              stats["policy"]==policy(m).value)
        check(len(results)==len(stats["completed"])==len(m["stages"]) and
              [row[-1] for row in results]==read(DEST/"wire.json"))
        _verify_spending(results,stats)
        check(len(list(DEST.glob("hold-*.json")))==len(results)==len(list(DEST.glob("live-receipt-*.json"))))
    if recheck:
        check(not partial and policy(m)!=POLICY)
        results=list(_recheck(m,results))
    data=dict(stages=[make_stage(*item,cov[item[0]["id"]]) for item in results],
              recheck=recheck)
    prefix="recheck-" if recheck else "partial-" if partial else ""
    save(prefix+"report.json",data,update=True)
    write_private(DEST/(prefix+"Discovery.html"),render(data))
    write_private(DEST/(prefix+"Claims.csv"),_csv(data))
    write_private(DEST/(prefix+"Catalogue.md"),_catalogue(data))
    return data


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    parser.add_argument("--recheck",action="store_true",
                        help="Check a later validator against the exact original prompts offline.")
    args=parser.parse_args()
    os.umask(0o077)
    export(partial=args.partial,recheck=args.recheck)
