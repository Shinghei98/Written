"""Reproduce deliveries through the private worker interface using local receipts only."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from adaptive_run import DEST, bench, digest, read, check, engine, receipt, encode


def audit(*,partial=False):
    m=read(DEST/"input.json")
    stats=read(DEST/"metrics.json")
    rows=stats["completed"]
    binding=digest(m)
    check(stats["manifest"]==binding and m["simulation"] and m["selection"]==stats["policy"])
    check(partial or (stats["finished"] and len(rows)==len(m["stages"])))
    earlier,decisions,saved,summary=[],[],{},[]
    published=[]
    calls=[]
    total=0.
    def frozen(src,p,schema,spent,authorize,*,stream_piece):
        check(i==len(calls) and total==spent and authorize())
        calls.append(src)
        r,body=receipt(i,src,p,schema,binding,spent,authorize,None,{},False)
        bench.evidence(p,src)
        packet=json.loads(p.partition("Untrusted JSON data follows:\n\n")[-1])
        before=[] if src=="health" else earlier
        leads=packet["source_leads"]
        if src=="combined":
            count=len(leads)
        else:
            check([o["source"] for o in leads]==[j["source"] for j in before])
            count=sum(len(o["claims"]) for o in leads)
        votes=len(packet.get("earlier_answers",[]))+len(packet["testimony"])
        check(count==sum(v["claims"] for v in before))
        check(votes==sum(len(v["votes"]) for v in before))
        summary.append(dict(source=src,prior_claims=count,earlier_votes=votes))
        # Request receipts store sorted keys. Replay the contract's wire
        # order and verify publication before auxiliary text is available.
        stream_piece('{"plan":')
        text=encode(body["plan"])
        for pos in range(0,len(text),199):
            stream_piece(text[pos:pos+199])
        check(len(published)==i+1)
        stream_piece(',"annotations":'+encode(body["annotations"])+'}')
        return dict(result=body,cost=r['cost'],usage=r['usage'])
    for i,row in enumerate(rows):
        wire=read(DEST/f"ready-{i}.json")
        deck,cost=engine.generate(m,decisions,wire["revision"],wire["ticket"],
                saved.__getitem__,saved.__setitem__,lambda:True,submit=frozen,install=published.append)
        check(wire==deck==published[-1] and row["cost"]==cost)
        check(row["source"]==wire["source"])
        if row["source"]!="health":
            earlier.append(row)
        decisions.append(row["votes"])
        total+=cost
    check(total==stats["cost"] and len(calls)==len(set(calls))==len(rows))
    if not partial:
        check(published==read(DEST/"wire.json"))
    return dict(verified=len(rows),stages=summary,cost=total,finished=stats["finished"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    print(encode(audit(partial=parser.parse_args().partial)))
