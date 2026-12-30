"""Exercise the new response ordering on frozen records. No new inferences.

The completed replies are transformed losslessly. The incomplete stage has
no recoverable plan. Rebuild only its input, never supply it with a response.
"""
import json
from copy import deepcopy
from contextlib import redirect_stdout
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from adaptive_run import (DEST, POLICY, Revision, base, bench, check,
                          digest, encode, engine, read, run, put)
from adaptive_export import interruption
from discovery_export import _answers, _recheck


def separate(result):
    """Move only unasked claims without effects to the second field."""
    plan=deepcopy(result["plan"])
    ids={q["target"] for q in plan["questions"]}
    for q in plan["questions"]:
        ids.update(u["claim"] for u in q["on_yes"]+q["on_no"])
    inventory={}
    for name in ("claims","links"):
        inventory[name]=[v for v in plan[name] if v["i"] not in ids]
        plan[name]=[v for v in plan[name] if v["i"] in ids]
    return dict(plan=plan,inventory=inventory,annotations=result["annotations"])


def unpack(runs):
    claims=[]
    for relation,status,basis,items in runs:
        for item in items:
            s,cue=(item,"") if isinstance(item,str) else item
            explanation=cue if basis=="literal" else " · ".join(
                filter(None,(relation,s,basis,cue)))
            claims.append([s,relation,status,explanation])
    return claims


def packet(prompt):
    return json.loads(prompt.partition("Untrusted JSON data follows:\n\n")[-1])


def size(value):
    return len(base.tokenizer().encode_ordinary(value))


def input_parts(packet):
    """Estimate field costs by removing each disjoint section once, in order."""
    data=deepcopy(packet)
    def strip(*names):
        before=size(encode(data))
        for name in names:
            data.pop(name,None)
        return before-size(encode(data))
    return dict(leads=strip("source_leads"),history=strip("earlier_answers","testimony"),
                evidence=strip("records"))


def spend_report(measurements,stats,failure,totals):
    from discovery_report import write_private
    used=stats["completed"]
    data=[dict(source=x["source"],cost=x["cost"],**x["usage"]) for x in used]
    names={stage["id"]:stage["name"] for stage in read(DEST/"input.json")["stages"]}
    if failure:
        data.append(failure)
    def cost(value):
        return f"${value:.4f}"
    inputs=sum(t["input_tokens"] for t in data)
    outputs=sum(t["output_tokens"] for t in data)
    total=engine.price(inputs,outputs)
    check(abs(total-sum(item["cost"] for item in data))<1e-9)
    lines=["# Sol usage for this private attempt","",
           f"The estimated {cost(total)} covers {len(data)} requests. "
           "Previously generated photo labels, hosting and later profile work are excluded.",
           ""]
    if failure:
        lines.extend([f'The last request reached {failure["output_tokens"]:,} output tokens. '
                      f'Its {cost(failure["cost"])} is included. There was no verified final deck. '
                      'The cost of a successful full run remains unknown.',""])
    lines.extend(["| Stage | Input tokens | Output tokens | Input cost | Output cost | Total |",
                  "|---|---:|---:|---:|---:|---:|"])
    for item,row in zip(data,measurements,strict=True):
        check(item["source"]==row["source"])
        a,b=item["input_tokens"],item["output_tokens"]
        name=names[row["source"]]
        if item is failure:
            name+=" (incomplete)"
        lines.append(f'| {name} | {a:,} | {b:,} | {cost(engine.price(a,0))} | '
                     f'{cost(engine.price(0,b))} | {cost(item["cost"])} |')
    lines+= [f'| **Total** | {inputs:,} | {outputs:,} | {cost(engine.price(inputs,0))} | '
             f'{cost(engine.price(0,outputs))} | **{cost(total)}** |',"",
             "## What went into the requests","",
             "Usage totals use the recorded input and output token counts and the worker’s rates. "
             "The input split below is approximate. The local tokenizer measured the change as "
             "each field was removed once. The remainder includes instructions, schema and framing.","",
             "| Input | Approximate tokens | Estimated cost |","|---|---:|---:|"]
    remaining=inputs
    for name,field in [("Prior source context","leads"),("Prior answers","history"),("Evidence","evidence")]:
        n=sum(x[field] for x in measurements)
        lines.append(f"| {name} | {n:,} | {cost(engine.price(n,0))} |")
        remaining-=n
    lines.extend([f"| Remainder | {remaining:,} | {cost(engine.price(remaining,0))} |","",
        "## Offline test","",
        "All prior claims and answers decoded identically. The estimated reduction in input "
        f'is {cost(totals["estimated_input_saving"])}. Holding the attempted output volume '
        f'constant would put this attempt at {cost(total-totals["estimated_input_saving"])}. '
        "No new request was made. Actual output volume, latency and successful completion remain untested.",
        "", "The response ordering test used only completed requests. It left all proposals, "
        "verified questions and answer effects intact relative to the wording replay. "
        f'The text needed before validating a deck went from {totals["prefix_before"]:,} '
        f'to {totals["prefix_after"]:,} local tokens. This moves text later in the same '
        "response. It does not remove those output charges.",""])
    write_private(DEST/"Spend.md","\n".join(lines))


def audit():
    m=read(DEST/"input.json")
    with redirect_stdout(None):
        complete=run(m,"replay",partial=True)
    stats=read(DEST/"metrics.json")
    failure=interruption(m,complete,stats)
    check(len(m["stages"])==len(complete)+bool(failure))
    frozen=list(_recheck(m,complete,revision=Revision.ADAPTIVE_EXAMPLES))
    prior=[]
    measurements=[]

    class InputOnly(Exception):
        pass

    for i,stage in enumerate(m["stages"]):
        src=stage["id"]
        history=[] if src=="health" else prior
        row=dict(source=src)
        original=[]
        def capture(p,s):
            h=read(DEST/f"hold-{i}.json")
            check(h["stamp"]==digest([engine.core.SOL,p,s]))
            original.append(packet(p))
            row.update(input_parts(original[0]))
            row["input_before"]=base.size(p,s)[0]
            raise InputOnly
        def open_with(reader,version):
            return engine.open_stage(deepcopy(stage),history,m["owner"],reader,lambda:True,
                                     comparative=version)
        try:
            open_with(capture,POLICY)
        except InputOnly:
            check(len(original)==1)
        installed=[]
        def replay(p,s):
            bench.evidence(p,src)
            row["input_after"]=base.size(p,s)[0]
            new=packet(p)
            if src!="combined":
                for item in new["source_leads"]:
                    item["claims"]=unpack(item["claims"])
            check(original==[new],"Prior claims, evidence or testimony changed")
            row["lead_count"]=(len(new["source_leads"]) if src=="combined" else
                          sum(len(item["claims"]) for item in new["source_leads"]))
            row["votes"]=len(new["testimony"])+len(new.get("earlier_answers",[]))
            if i==len(complete):
                check(failure and failure["source"]==src)
                row["input_only"]=True
                raise InputOnly
            result=complete[i][1]["result"]
            split=separate(result)
            stream=engine.plan_stream(stage,history,m["owner"],p,s,"offline","offline",
                   lambda:True,installed.append,policy=Revision.DECK_FIRST)
            prefix='{"plan":'+encode(split["plan"])
            row.update(prefix_before=size('{"plan":'+encode(result["plan"])),
                       prefix_after=size(prefix),core_claims=len(split["plan"]["claims"]),
                       inventory_claims=len(split["inventory"]["claims"]))
            for pos in range(0,len(prefix),179):
                stream.feed(prefix[pos:pos+179])
            check(len(installed)==1 and installed[0]==frozen[i][-1])
            stream.feed(',"inventory":'+encode(split["inventory"])+
                        ',"annotations":'+encode(split["annotations"])+'}')
            stream.finish(split)
            return split
        try:
            first=open_with(replay,Revision.DECK_FIRST)
        except InputOnly:
            check(i==len(complete) and not installed)
        else:
            wire=engine.compile_deck(first,src,"offline","offline")
            check(installed==[wire])
            wire_nodes={v["id"]:v for v in wire["nodes"]}
            before=frozen[i][2]
            check(_answers(before,wire,wire_nodes)==_answers(first,wire,wire_nodes))
            check(before._plan._claims==first._plan._claims and
                  before._plan.exclusions==first._plan.exclusions)
            # Original selected history only, exactly as in the paid run.
            if src not in ("health","combined"):
                prior.append(complete[i][3])
        measurements.append(row)
    totals={k:sum(t.get(k,0) for t in measurements) for k in
            ("input_before","input_after","prefix_before","prefix_after","core_claims","inventory_claims")}
    totals.update(verified_decks=len(complete),verified_requests=len(measurements),
                  estimated_input_saving=engine.price(totals["input_before"]-totals["input_after"],0))
    put("offline-order.json",dict(totals=totals,stages=measurements),True)
    spend_report(measurements,stats,failure,totals)
    return totals


if __name__=="__main__":
    os.umask(0o077)
    with patch("socket.socket.connect",side_effect=AssertionError("Offline only")):
        print(encode(audit()))
