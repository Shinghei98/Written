"""One private progressive pass, plus deterministic offline replay. Never deploy."""
import argparse
from copy import deepcopy
from contextlib import contextmanager
import fcntl
from functools import lru_cache
import os
from pathlib import Path
import sys
from time import perf_counter, time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_run as bench
from compare_run import BASE, read, digest, checked, check, encode, Revision, engine, anchor_reader
from written_ontology import observation_rows

DEST = BASE.parent / "discovery"
POLICY = Revision.DISCOVERY


def policy(manifest):
    selected=Revision(manifest["selection"])
    check(selected in (Revision.DISCOVERY_INITIAL,Revision.DISCOVERY))
    return selected


@contextmanager
def _reserve_lock():
    """Serialize a later grouping correction with the creation of a new hold."""
    with (DEST/".reserve.lock").open("a") as stream:
        fcntl.flock(stream,fcntl.LOCK_EX)
        yield


def save(name, data, *, update=False, directory=None):
    folder=DEST if directory is None else directory
    check(folder.resolve()==folder and folder.stat().st_mode & 0o077 == 0)
    target=folder/name
    check(target.parent==folder and not target.is_symlink())
    path=folder/uuid4().hex if update else target
    with path.open("xb") as f:
        f.write(encode(data).encode())
        f.flush()
        os.fsync(f.fileno())
    if update:
        os.replace(path,target)
    fd=os.open(folder,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@lru_cache
def tokenizer():
    # Only use the preinstalled local encoding. No vocabulary download here.
    cache=BASE.parent/"token-cache"
    check(cache.is_dir() and any(cache.iterdir()),"Install local token vocabulary first")
    os.environ["TIKTOKEN_CACHE_DIR"]=str(cache)
    sys.path.append(str(BASE.parent/"measure/runtime"))
    import tiktoken
    return tiktoken.get_encoding("o200k_base")


def size(prompt,schema):
    # Count the complete serialized body with a margin. This is an estimate,
    # not provider billing. Reconcile input and output from the receipt.
    body=anchor_reader._request(engine.core.SOL,prompt,schema,(),32000)
    estimate=len(tokenizer().encode_ordinary(body.decode()))
    return estimate, min(len(body)+2048, int(1.2*estimate)+2048)


def budget(binding):
    # The optional increase belongs only to this sealed, simulated run.
    path=DEST/"budget.json"
    if not path.exists():
        return bench.CEILING
    decision=read(path)
    check(set(decision)=={"manifest","usd"} and decision["manifest"]==binding
          and type(decision["usd"]) in (float,int) and decision["usd"]>=bench.CEILING)
    return decision["usd"]


def fresh(i,source,prompt,schema,stamp,binding,spent,valid):
    estimate,padded=size(prompt,schema)
    ceiling=budget(binding)
    # Preserve space for broad discovery including a larger final combination.
    available=int((ceiling-spent-engine.price(padded,0))*1e6/12)
    cap=min(32000,available)
    check(cap>=8000,"Insufficient reserve. No call submitted.")
    reserved=[]
    def reserve(*,model,image_count,body_bytes,max_output_tokens):
        check(valid() and not reserved and model==engine.core.SOL and image_count==0
              and cap==max_output_tokens and padded<=body_bytes+2050)
        maximum=engine.price(padded,cap)
        check(spent+maximum<=ceiling)
        with _reserve_lock():
            check(valid())
            save(f"hold-{i}.json",dict(manifest=binding,stamp=stamp,spent=spent,
                 source=source,estimated_input=estimate,max_output=cap,maximum=maximum))
        reserved.append(maximum)
        return valid()
    t=perf_counter()
    result,usage=anchor_reader.call(prompt,schema,model=engine.core.SOL,transport="api",
            saved_project=True,timeout=1000,max_output_tokens=cap,reserve=reserve)
    cost=engine.price(usage["input_tokens"],usage["output_tokens"])
    receipt=dict(source=source,stamp=stamp,cost=cost,usage=usage,result=result,
                 checksum=digest(result),seconds=perf_counter()-t)
    save(f"live-receipt-{i}.json",receipt)
    check(reserved and cost<=reserved[0] and valid() and spent+cost<=ceiling)
    return receipt


def _same_prefix(old,new,index):
    """A later event correction can never change a submitted request."""
    check(old["simulation"] is new["simulation"] is True and
          len(old["stages"])==len(new["stages"]) and 0<=index<len(new["stages"]))
    check(dict(old,stages=old["stages"][:index+1])==dict(new,stages=new["stages"][:index+1]))
    for a,b in zip(old["stages"][index+1:],new["stages"][index+1:]):
        if a==b:
            continue
        check(a["id"]==b["id"]=="photos" and dict(a,cards=[])==dict(b,cards=[]))
        check(all(dict(c,event=d["event"])==d for c,d in zip(a["cards"],b["cards"],strict=True)))


def refresh_events():
    """Rebind only unsubmitted photo groupings. Outstanding calls keep their hold.

    Stop the previous worker via its normal revision check. Its in-flight
    response is written before that check. Do not resume until the committed
    receipts match every existing hold.
    """
    import discovery_inputs
    old=read(DEST/"input.json")
    new,coverage=discovery_inputs.build()
    new["selection"]=policy(old).value
    check(old!=new and coverage==read(DEST/"coverage.json"))
    with _reserve_lock():
        check(read(DEST/"input.json")==old)
        held=[i for i in range(len(old["stages"])) if (DEST/f"hold-{i}.json").exists()]
        check(held and held==list(range(len(held))))
        _same_prefix(old,new,max(held))
        save("original-events.json",old)
        save("input.json",new,update=True)


def obtain(i,source,prompt,schema,binding,spent,valid,submit):
    stamp=digest([engine.core.SOL,prompt,schema])
    path=DEST/f"live-receipt-{i}.json"
    hold=DEST/f"hold-{i}.json"
    if path.exists() or hold.exists():
        check(path.exists() and hold.exists(),"Unsettled reservation. No retry.")
        h=read(hold)
        check((h["stamp"],h["source"],h["spent"])==(stamp,source,spent))
        if h["manifest"]!=binding:
            old=read(DEST/"original-events.json")
            new=read(DEST/"input.json")
            check(h["manifest"]==digest(old) and binding==digest(new))
            _same_prefix(old,new,i)
        r=read(path)
        check(r["cost"]<=h["maximum"] and spent+r["cost"]<=budget(binding))
    else:
        check(submit and valid(),"No receipt available")
        r=fresh(i,source,prompt,schema,stamp,binding,spent,valid)
    return r,checked(r,source,stamp)


def freeze():
    import discovery_inputs
    m,coverage=discovery_inputs.build()
    saved=DEST/"input.json"
    m["selection"]=(policy(read(saved)) if saved.exists() else POLICY).value
    check(m["simulation"] is True and m["expires"]>time())
    check(m["owner"]==read(BASE/"input.json")["owner"])
    check([s["id"] for s in m["stages"]]==[s["id"] for s in read(BASE/"input.json")["stages"]])
    DEST.mkdir(mode=0o700,exist_ok=True)
    for filename,obj in (("input.json",m),("coverage.json",coverage)):
        if not (DEST/filename).exists():
            save(filename,obj)
        check(read(DEST/filename)==obj,"Frozen input changed")
    return m


def simulate(manifest, mode, *, partial=False):
    check(not partial or mode=="replay")
    selected=policy(manifest)
    check(manifest["simulation"] is True)
    binding=digest(manifest)
    original=read(BASE/"state.json")
    def valid():
        return mode=="replay" or (manifest["expires"]>time() and
            read(BASE/"state.json")==original and digest(read(DEST/"input.json"))==binding)
    check(valid() and original["simulation"] and original["manifest"]==digest(read(BASE/"input.json")))
    stages=manifest["stages"]
    check(len(set(s["id"] for s in stages))==len(stages) and stages[-1]["id"]=="combined")
    history,summary,results = [],[],[]
    spent=0.
    for i,stage in enumerate(stages):
        if partial and not (DEST/f"live-receipt-{i}.json").exists():
            break
        source=stage["id"]
        receipt={}
        def fetch(prompt,schema):
            check(not receipt and valid())
            bench.evidence(prompt,source)
            if mode=="check":
                num,_=size(prompt,schema)
                receipt.update(estimate=num)
                return dict(claims=[],options=[],note="Offline validation.")
            r,body=obtain(i,source,prompt,schema,binding,spent,valid,mode=="submit")
            receipt.update(r)
            return body
        start=perf_counter()
        first=engine.open_stage(deepcopy(stage),[] if source=="health" else history,
                                manifest["owner"],fetch,valid,comparative=selected)
        check(receipt)
        revision=digest([binding,i,receipt.get("stamp","")])
        wire=engine.compile_deck(first,source,revision,digest([revision,"simulated"]))
        check(len(encode(wire).encode())<4_000_000)
        cursor=first
        votes=[]
        while cursor.offers():
            votes.append("yes")
            cursor=engine.advance(cursor,"yes")
        settled=engine.finish(first,votes)
        if source not in ("health","combined"):
            history.append(settled)
        if mode=="check":
            print(encode(dict(stage=source,rows=len(stage["cards"]),empty_prior_tokens=receipt["estimate"])))
            continue
        spent+=receipt["cost"]
        row=dict(source=source,seconds=receipt["seconds"],cost=receipt["cost"],votes=votes,
                 usage=receipt["usage"],nodes=len(wire["nodes"]),claims=len(settled._state.claims),
                 proposals=len(receipt["result"]["claims"]),issues=len(first._plan.card_issues))
        summary.append(row)
        results.append((stage,receipt,first,settled,wire))
        if mode=="submit":
            save("metrics.json",dict(completed=summary,finished=i+1==len(stages),cost=spent,
                                     manifest=binding,policy=selected.value),update=True)
        print(encode(dict(stage=source,seconds=round(row["seconds"],1),total=round(spent,6),
                          claims=row["claims"],proposed=row["proposals"],cards=len(votes),
                          nodes=row["nodes"],issues=row["issues"])),flush=True)
    if mode=="submit":
        save("wire.json",[wire for *_,wire in results],update=True)
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["check","submit","replay"])
    parser.add_argument("--authorized-ceiling", type=float,
                        help="Run-specific approved amount in USD. Never modifies app limits.")
    args=parser.parse_args()
    os.umask(0o077)
    manifest=freeze() if args.mode!="replay" else read(DEST/"input.json")
    if args.authorized_ceiling is not None:
        import math
        amount=args.authorized_ceiling
        check(args.mode=="submit" and math.isfinite(amount) and amount>=bench.CEILING)
        binding=digest(manifest)
        if not (DEST/"budget.json").exists():
            save("budget.json",dict(manifest=binding,usd=amount))
        check(budget(binding)==amount)
    simulate(manifest,args.mode)
