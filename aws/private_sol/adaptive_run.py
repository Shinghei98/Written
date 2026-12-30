"""Stream one private, grounded deck per stage. Only submit can call Sol."""
import argparse
import os
import sys
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from time import time,perf_counter

sys.path.insert(0,str(Path(__file__).resolve().parent))
import discovery_run as base
from discovery_run import BASE, Revision, bench, anchor_reader, engine, digest, read, checked, check, encode
import adaptive_plan as policy

DEST=BASE.parent/"adaptive"
POLICY=Revision.ADAPTIVE
EMPTY=dict(plan=dict(claims=[],questions=[],links=[],note="Dry run."),annotations=[])


def put(name,data,update=False):
    base.save(name,data,update=update,directory=DEST)


def freeze():
    """Reuse the authorized observations only. No benchmark predictions or answers."""
    import discovery_inputs
    sys.path.append(str(BASE.parents[1]/"dual-anchors"))
    m,cov=discovery_inputs.build()
    check(m["simulation"] is True and time()<m["expires"])
    check(dict(m,selection=base.Revision.DISCOVERY_INITIAL.value)==read(base.DEST/"input.json"))
    check(cov==read(base.DEST/"coverage.json"))
    m["selection"]=POLICY.value
    DEST.mkdir(mode=0o700,exist_ok=True)
    for filename,obj in (("input.json",m),("coverage.json",cov)):
        if not (DEST/filename).exists():
            put(filename,obj)
        check(read(DEST/filename)==obj,"Changed simulation")
    return m


def ceiling(binding):
    p=DEST/"budget.json"
    if not p.exists():
        return bench.CEILING
    b=read(p)
    check(b["binding"]==binding and b["usd"]>=bench.CEILING)
    return b["usd"]


@dataclass(frozen=True)
class Trial:
    """Pin the protocol, storage and budget without changing another trial's globals."""
    source: Path
    dest: Path
    policy: Revision
    empty: dict
    limit: Callable[[str], float]

    def put(self,name,data,update=False):
        base.save(name,data,update=update,directory=self.dest)


def _adaptive():
    return Trial(BASE,DEST,POLICY,EMPTY,ceiling)


def fresh(i,source,prompt,schema,stamp,binding,spent,current,stream,clock,*,trial=None):
    trial=trial or _adaptive()
    estimate,padded=base.size(prompt,schema)
    limit=trial.limit(binding)
    cap=min(32000,int((limit-spent-engine.price(padded,0))*1e6/12))
    check(cap>=8000,"Insufficient reserve before submission")
    reserved=[]
    def reserve(*,model,image_count,body_bytes,max_output_tokens):
        check(not reserved and model==engine.core.SOL and image_count==0 and
              cap==max_output_tokens and padded<=body_bytes+2050)
        maximum=engine.price(padded,cap)
        check(spent+maximum<=limit and current())
        trial.put(f"hold-{i}.json",dict(manifest=binding,source=source,spent=spent,stamp=stamp,
            estimated_input=estimate,max_output=cap,maximum=maximum))
        reserved.append(maximum)
        return current()
    start=perf_counter()
    def piece(text):
        if text and "first_seconds" not in clock:
            clock["first_seconds"]=perf_counter()-start
        stream.feed(text)
    def status(state,usage):
        trial.put(f"usage-{i}.json",dict(source=source,stamp=stamp,status=state,usage=usage))
    clock["start"]=start
    result,usage=anchor_reader.call(prompt,schema,model=engine.core.SOL,transport="api",
         saved_project=True,timeout=1000,max_output_tokens=cap,reserve=reserve,
         stream_piece=piece,stream_status=status)
    seconds=perf_counter()-start
    cost=engine.price(usage["input_tokens"],usage["output_tokens"])
    r=dict(source=source,stamp=stamp,seconds=seconds,result=result,checksum=digest(result),
        usage=usage,cost=cost,first_seconds=clock.get("first_seconds"),
        ready_seconds=clock.get("ready_seconds"),validation_seconds=clock.get("validation_seconds"))
    trial.put(f"live-receipt-{i}.json",r)
    stream.finish(result)
    check(current() and reserved and cost<=reserved[0] and spent+cost<=limit)
    return r


def receipt(i,source,prompt,schema,binding,spent,current,stream,clock,submit,*,trial=None):
    trial=trial or _adaptive()
    stamp=digest([engine.core.SOL,prompt,schema])
    path=trial.dest/f"live-receipt-{i}.json"
    hold=trial.dest/f"hold-{i}.json"
    usage=trial.dest/f"usage-{i}.json"
    if not path.exists() and not hold.exists():
        check(submit and current(),"Missing receipt")
        check(not usage.exists() and not (trial.dest/f"ready-{i}.json").exists(),
              "Missing hold for a previously attempted request")
        fresh(i,source,prompt,schema,stamp,binding,spent,current,stream,clock,trial=trial)
    check(path.exists() and hold.exists(),"Unsettled call. Never retry.")
    h=read(hold)
    check((h["manifest"],h["source"],h["stamp"],h["spent"])==(binding,source,stamp,spent))
    r=read(path)
    check(r["cost"]<=h["maximum"] and spent+r["cost"]<=trial.limit(binding))
    check(read(usage)==dict(source=source,stamp=stamp,status="completed",usage=r["usage"]))
    check(0<=r["first_seconds"]<=r["ready_seconds"]<=r["seconds"])
    return r,checked(r,source,stamp)


def run(m,mode,*,partial=False,trial=None):
    trial=trial or _adaptive()
    check(mode in ("check","submit","replay"))
    check(m["simulation"] is True and m["selection"]==trial.policy.value)
    check(not partial or mode=="replay")
    binding=digest(m)
    original=read(trial.source/"state.json")
    check(original["simulation"] and original["manifest"]==digest(read(trial.source/"input.json")))
    def valid():
        return mode=="replay" or time()<m["expires"]
    def current():
        return valid() and (mode=="replay" or (
            read(trial.source/"state.json")==original and digest(read(trial.dest/"input.json"))==binding))
    check(current())
    stages=m["stages"]
    check(len(set(s["id"] for s in stages))==len(stages) and stages[-1]["id"]=="combined")
    history,rows,results=[],[],[]
    spent=0.
    for i,stage in enumerate(stages):
        if partial and not (trial.dest/f"live-receipt-{i}.json").exists():
            break
        source=stage["id"]
        revision=digest([binding,i,rows])
        ticket=digest([revision,"simulation"])
        prefix=[] if source=="health" else history
        paid={}
        clock={}
        preview=[]
        def install(wire):
            check(not preview and current())
            preview.append(wire)
            if mode=="check":
                return
            trial.put(f"ready-{i}.json",wire)
            clock["ready_seconds"]=perf_counter()-clock["start"]
            clock["validation_seconds"]=perf_counter()-clock["plan_closed"]
            print(encode(dict(stage=source,ready=round(clock["ready_seconds"],2),
                              nodes=len(wire["nodes"]))),flush=True)
        def fetch(p,s):
            check(not paid and current())
            bench.evidence(p,source)
            stream=engine.plan_stream(stage,prefix,m["owner"],p,s,revision,ticket,valid,install,
                                      policy=trial.policy)
            publish=stream.install
            def closed(value):
                clock["plan_closed"]=perf_counter()
                publish(value)
            stream.install=closed
            if mode=="check":
                # Encode using schema order, including a closed prefix and annotations.
                import json
                import jsonschema
                jsonschema.Draft202012Validator.check_schema(s)
                text=json.dumps(trial.empty)
                for k in range(0,len(text),7):
                    stream.feed(text[k:k+7])
                stream.finish(trial.empty)
                paid["estimate"]=base.size(p,s)[0]
                return deepcopy(trial.empty)
            r,body=receipt(i,source,p,s,binding,spent,current,stream,clock,mode=="submit",trial=trial)
            paid.update(r)
            return body
        first=engine.open_stage(deepcopy(stage),prefix,m["owner"],fetch,valid,comparative=trial.policy)
        check(paid)
        wire=engine.compile_deck(first,source,revision,ticket)
        check(len(encode(wire).encode())<4_000_000 and current())
        if mode=="check":
            check(preview==[wire])
            print(encode(dict(source=source,rows=len(stage["cards"]),estimate=paid["estimate"])))
            history.extend([engine.finish(first,[])] if source not in ("health","combined") else [])
            continue
        check(read(trial.dest/f"ready-{i}.json")==wire and (not preview or preview==[wire]))
        cursor=first
        votes=[]
        while cursor.offers():
            votes.append("yes")
            cursor=engine.advance(cursor,"yes")
        settled=engine.finish(first,votes)
        if source not in ("health","combined"):
            history.append(settled)
        spent+=paid["cost"]
        row={k:paid[k] for k in ("source","seconds","first_seconds","ready_seconds",
                                   "validation_seconds","cost","usage")}
        row.update(votes=votes,nodes=len(wire["nodes"]),claims=len(settled._state.claims),
            proposals=sum(len(paid["result"][k]["claims"]) for k in ("plan","inventory")
                          if k in paid["result"]),issues=len(first._plan.card_issues))
        rows.append(row)
        results.append((stage,paid,first,settled,wire))
        if mode=="submit":
            trial.put("metrics.json",dict(completed=rows,finished=i+1==len(stages),
                cost=spent,manifest=binding,policy=trial.policy.value),True)
        print(encode(dict(stage=source,claims=row["claims"],proposed=row["proposals"],
            yes=len(votes),nodes=row["nodes"],issues=row["issues"],seconds=round(row["seconds"],1),
            ready=round(row["ready_seconds"],1),total=round(spent,6))),flush=True)
    if mode=="submit":
        trial.put("wire.json",[r[-1] for r in results],True)
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("check","submit","replay"))
    parser.add_argument("--authorized-ceiling",type=float)
    args=parser.parse_args()
    os.umask(0o077)
    m=read(DEST/"input.json") if args.mode=="replay" else freeze()
    if args.authorized_ceiling is not None:
        import math
        amount=args.authorized_ceiling
        check(args.mode=="submit" and math.isfinite(amount) and amount>=bench.CEILING)
        if not (DEST/"budget.json").exists():
            put("budget.json",dict(usd=amount,binding=digest(m)))
        check(ceiling(digest(m))==amount)
    run(m,args.mode)
