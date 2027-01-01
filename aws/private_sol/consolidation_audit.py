"""Offline verification of staged context, complete delivery and local branches."""
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
import argparse
import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import consolidation_run as runner
from consolidation_run import DEST, read, check, engine, encode, bench, digest
from discovery_export import _verify_spending
from consolidated_plan import evidence_units,independent


def summarize(state):
    out=[]
    for c in state.claims:
        group=c.get("consolidation")
        out.append([c["subject"],c["relation"],state.status.get(c["id"],"unresolved"),
                    group["scope"] if group else ""])
    return [c for c in out if c[-1]] or out


def joint_inventory(previous):
    """Reconstruct each lead, including its reindexed evidence and testimony."""
    rows=answers=0
    result=[]
    for name,state in previous:
        for claim in state.claims:
            result.append([name,claim["subject"],claim["form"],claim["relation"],
                           state.status.get(claim["id"],"unresolved"),
                           [rows+i for i in claim["support"]],
                           [rows+i for i in claim["against"]],
                           [-i if i<0 else answers+i for i in claim["testimony"]],
                           claim.get("consolidation",{}).get("scope","")])
        rows+=len(state.cards)
        answers+=len(state.history)
    return result


def verify_paths(start):
    plan=start._plan
    state=start.review()
    checks=Counter()
    def walk(cur,asked,skipped):
        here=cur._state
        if not here.queue:
            checks["paths"]+=bool(asked)
            return
        offer,=here.queue
        n=offer["target"]
        rule=plan.rules[n]
        group=plan.groups[n]
        check(n not in asked and rule["family"] not in skipped and len(asked)<state.limit)
        check(group["scope"] in {"personal","mixed"})
        check(all(asked.get(k) in ("yes","favourite") for k in rule["requires"]))
        check(all(asked.get(k)=="no" for k in rule["after_no"]))
        claim=next(c for c in here.claims if c["id"]==n)
        check(group["scope"]!="mixed" or group["choice"] in claim["support"])
        if here.global_phase:
            check(independent(here.cards,claim["support"]))
        for vote in engine.core.CHOICES:
            nxt=engine.advance(cur,vote)
            st=nxt._state
            check(st.history[:-1]==here.history and st.history[-1]["answer"]==vote)
            if vote=="skip":
                check(st.status==here.status and not st.changes)
            else:
                check(st.status[n]=={"yes":"confirmed","no":"denied",
                                     "favourite":"confirmed favourite"}[vote])
                for k,v in st.status.items():
                    if k!=n and here.status.get(k)!=v:
                        check(v in {"weakened","strengthened","suspended"})
            check(all(all(asked.get(j,vote if j==n else None) in ("yes","favourite")
                          for j in plan.rules[c["id"]]["requires"])
                      for c in st.claims if c["id"] in plan._options))
            checks["transitions"]+=1
            walk(nxt,{**asked,n:vote},skipped | ({rule["family"]} if vote=="skip" else set()))
    walk(start,{},set())
    for n,g in plan.groups.items():
        c=plan._claims[n]
        events,sources=evidence_units(state.cards,c["support"])
        check(events and len(events)==g["events"] and sorted(sources)==g["sources"])
        check(g["scope"]!="instrumental" or n not in plan._options)
    return dict(checks)


def audit(partial=False):
    return audit_trial(runner,DEST,partial)


def audit_trial(trial,folder,partial=False):
    """Recheck the exact protocol and storage of an opt-in, deck-first trial."""
    m=read(folder/"input.json")
    stats=read(folder/"metrics.json")
    binding=digest(m)
    check(stats["manifest"]==binding and m["simulation"] and m["selection"]==trial.POLICY.value)
    check(stats["finished"] or partial)
    with redirect_stdout(None):
        replay=trial.run(m,"replay",partial=partial)
    _verify_spending(replay,stats)
    earlier,decisions,saved,summary=[],[],{},[]
    published=[]
    total=0.
    def frozen(src,prompt,spec,spent,authorize,*,stream_piece):
        check(i==len(summary) and spent==total and authorize())
        r,body=trial.receipt(i,src,prompt,spec,binding,spent,authorize,None,{},False)
        bench.evidence(prompt,src)
        packet=json.loads(prompt.partition("Untrusted JSON data follows:\n\n")[-1])
        before=[] if src=="health" else earlier
        leads=packet["source_leads"]
        votes=packet.get("earlier_answers",[])+packet["testimony"]
        check([(a["answer"],a["question"]) for a in votes]==[
            (a["answer"],a["question"]) for _,state in before for a in state.history])
        if src=="combined":
            check(leads==joint_inventory(before))
            count=len(leads)
        else:
            check([(x["source"],x["claims"]) for x in leads]==[
                (name,summarize(state)) for name,state in before])
            count=sum(len(x["claims"]) for x in leads)
        # Exercise the ordinary worker's reservation against its actual serialized
        # request. The opt-in private trial uses a separate estimated token budget.
        # Never read a credential or submit another request in this audit.
        guard={}
        def probe(text,schema,*,model,transport,reserve,max_output_tokens,**kwargs):
            check(transport=="api" and text==prompt and schema==spec)
            payload=engine.anchor_reader._request(model,text,schema,(),max_output_tokens,
                                                  stream=kwargs.get("stream_piece") is not None)
            allowed=reserve(model=model,image_count=0,body_bytes=len(payload),
                            max_output_tokens=max_output_tokens)
            guard.update(allowed=allowed,output_cap=max_output_tokens)
            return body,r["usage"]
        # Older policies may replay a provider count. Breadth must count
        # locally and must never submit a second request.
        with patch.object(engine.anchor_reader,"call",side_effect=probe) as transport, \
             patch.object(engine,"count_input",return_value=r["usage"]["input_tokens"]) as counter:
            estimate=engine.infer(src,prompt,spec,spent,authorize,stream_piece=lambda piece:None)
            guard.update(estimate["reservation"])
            check(transport.call_count==1 and estimate["cost"]==r["cost"] and guard)
            if m["selection"]=="breadth-v1":
                check(not counter.called and guard["count_method"] in ("bytes","o200k_base"))
        summary.append(dict(source=src,prior_claims=count,earlier_votes=len(votes),
                            worker_reservation=guard))
        stream_piece('{"plan":')
        text=encode(body["plan"])
        for pos in range(0,len(text),161):
            stream_piece(text[pos:pos+161])
        check(len(published)==i+1)
        stream_piece(',"inventory":'+encode(body["inventory"])+
                     ',"annotations":'+encode(body["annotations"])+'}')
        return dict(result=body,cost=r["cost"],usage=r["usage"])
    for i,(_,record,initial,settled,wire) in enumerate(replay):
        row=stats["completed"][i]
        check(all(row[k]==record[k] for k in ("first_seconds","ready_seconds",
                                              "validation_seconds","seconds")))
        check(row["votes"]==[a["answer"] for a in settled._state.history[settled._state.inherited_answers:]])
        check(row["claims"]==len(settled._state.claims) and row["nodes"]==len(wire["nodes"]))
        deck,cost=engine.generate(m,decisions,wire["revision"],wire["ticket"],
            saved.__getitem__,saved.__setitem__,lambda:True,submit=frozen,install=published.append)
        check(wire==deck==published[-1]==read(folder/f"ready-{i}.json"))
        check(row["source"]==wire["source"] and row["cost"]==cost)
        summary[-1].update(verify_paths(initial))
        if row["source"]!="health":
            earlier.append((row["source"],settled.review()))
        decisions.append(row["votes"])
        total+=cost
    check(total==stats["cost"] and len({s["source"] for s in summary})==len(replay))
    if not partial:
        check(published==read(folder/"wire.json") and len(replay)==len(m["stages"]))
    out=dict(verified=len(summary),cost=total,stages=summary,finished=stats["finished"])
    trial.put(("partial-" if partial else "")+"audit.json",out,True)
    return out


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    os.umask(0o077)
    with patch("socket.socket.connect",side_effect=AssertionError("No network in replay")):
        print(encode(audit(parser.parse_args().partial)))
