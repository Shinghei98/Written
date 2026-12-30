"""Offline reconstruction of exact, immutable adaptive receipts and all answers."""
import argparse
from html import escape
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import adaptive_run as runner
from adaptive_run import DEST, check, digest, read, policy
import adaptive_compare
import adaptive_play
from discovery_export import make_stage, _csv, _catalogue, _verify_spending, _recheck
from discovery_report import render, write_private, routes


def normalized(item,cov):
    stage,receipt,first,settled,wire=item
    result=policy.annotated(receipt["result"])
    s=make_stage(stage,dict(receipt,result=result),first,settled,wire,cov)
    rules=first._plan.rules
    for c in s["claims"]:
        o=rules.get(c["id"])
        if o and o["after_no"]:
            gate="Offer only after No on "+", ".join(f"#{n}" for n in o["after_no"])
            c["reason"]=" · ".join(filter(None,(c["reason"],gate)))
    for k in ("ready_seconds","first_seconds","validation_seconds","usage"):
        s[k]=receipt[k]
    return s


def branch_table(data):
    def clean(x):
        return escape(" ".join(str(x).split()),quote=False).replace("|","&#124;").replace("[","&#91;")
    out=["# All four answers","",
         "Q follows the simulated Yes path. B marks another reachable card or history. "
         "End means the current stage ends. Choose any answer in the interview player to explore it. "
         "Each subsequent stage uses the original simulated answers. None are personal confirmations.",""]
    if data.get("recheck"):
        out[0:1]=["# Offline wording check","",
            "Sol’s original responses and prior histories are fixed. Only the local wording checks "
            "changed. Timings and cost below belong to the original requests."]
    if data.get("incomplete"):
        failure=data["incomplete"]
        out.extend([f'**{clean(failure["name"])} did not complete.** Sol reached its output limit '
                    f'of {failure["output_tokens"]:,} tokens. No verified deck or claims returned. '
                    f'The failed call cost an estimated ${failure["cost"]:.6f}.', ""])
    for idx,s in enumerate(data["stages"],1):
        wire=s["wire"]
        nodes={v["id"]:v for v in wire["nodes"]}
        effects={v["id"]:v["answers"] for v in s["effects"]}
        path,reachable,_=routes(wire,nodes)
        labels={k:f"Q{i}" for i,k in enumerate(path,1)}
        labels.update({k:f"B{i}" for i,k in enumerate((n for n in reachable if n not in labels),1)})
        out.extend([f'## {idx}. {clean(s["name"])}',"",
            f'{s["retained"]} retained claims · {s["ready_seconds"]:.1f} s to a complete deck '
            f'· {s["seconds"]:.1f} s full request · estimated ' + f'\x24{s["cost"]:.4f}',""])
        if not nodes:
            out.extend(["No playable question.",""])
            continue
        def dest(n):
            return labels[n] if n else "End"
        out.extend(["| Card | Exact question | Yes | No | Skip | Favourite |",
                    "|---|---|---|---|---|---|"])
        for k,label in labels.items():
            n=nodes[k]
            out.append("| "+" | ".join([label,clean(n["question"])]+
                       [dest(n["next"][v]) for v in runner.engine.core.CHOICES])+" |")
        out.append("")
        for k,label in labels.items():
            out.extend([f'**{label} · {clean(nodes[k]["question"])}**',""])
            for a in runner.engine.core.CHOICES:
                nxt=dest(nodes[k]["next"][a])
                out.append(f'- **{a.title()} → {nxt}** · '+clean(" ".join(effects[k][a])))
            out.append("")
    return "\n".join(out)


def interruption(m,results,stats):
    """Bind a capped response to the exact missing stage. No inference or guessed claims."""
    i=len(results)
    if i>=len(m["stages"]) or not (DEST/f"usage-{i}.json").exists():
        return None
    hpath,upath=DEST/f"hold-{i}.json",DEST/f"usage-{i}.json"
    hold,usage=read(hpath),read(upath)
    stage=m["stages"][i]
    src=stage["id"]
    check(len(stats["completed"])==i and not stats["finished"] and
          stats["policy"]==m["selection"]==runner.POLICY.value and
          stats["manifest"]==digest(m)==hold["manifest"] and
          stats["cost"]==hold["spent"] and usage["status"]=="incomplete")
    _verify_spending(results,stats)
    check(not (DEST/f"live-receipt-{i}.json").exists() and not (DEST/f"ready-{i}.json").exists())
    check(len(list(DEST.glob("hold-*.json")))==len(list(DEST.glob("usage-*.json")))==i+1)
    prior=[] if src=="health" else [row[3] for row in results if row[0]["id"]!="health"]
    # Reconstruct the exact submitted packet. Stop before evaluating any result.
    class Bound(Exception):
        pass
    def verify(prompt,spec):
        runner.bench.evidence(prompt,src)
        check(hold["source"]==usage["source"]==src and
              hold["stamp"]==usage["stamp"]==digest([runner.engine.core.SOL,prompt,spec]))
        raise Bound
    try:
        runner.engine.open_stage(stage,prior,m["owner"],verify,lambda:True,comparative=runner.POLICY)
    except Bound:
        pass
    else:
        raise ValueError("Missing prompt binding")
    a,b=(usage["usage"][k] for k in ("input_tokens","output_tokens"))
    check(type(a) is int and a>=0 and type(b) is int and b==hold["max_output"]>0)
    cost=runner.engine.price(a,b)
    seconds=upath.stat().st_mtime-hpath.stat().st_mtime
    check(seconds>=0 and cost<=hold["maximum"] and
          stats["cost"]+cost<=runner.ceiling(digest(m)))
    return dict(status=usage["status"],source=src,name=stage["name"],input_tokens=a,
                output_tokens=b,cost=cost,seconds=seconds)


def export(partial=False):
    m=read(DEST/"input.json")
    cov=read(DEST/"coverage.json")
    results=runner.run(m,"replay",partial=partial)
    check(results)
    stats=read(DEST/"metrics.json")
    failed=interruption(m,results,stats) if partial else None
    if not partial:
        check(stats["finished"] and stats["manifest"]==digest(m) and stats["policy"]==runner.POLICY.value)
        check(len(results)==len(stats["completed"])==len(m["stages"]) and
              [row[-1] for row in results]==read(DEST/"wire.json"))
        _verify_spending(results,stats)
        for glob in ("live-receipt-*","hold-*","ready-*","usage-*"):
            check(len(list(DEST.glob(glob+".json")))==len(results))
    def publish(inputs,prefix,offline):
        data=dict(stages=[normalized(r,cov[r[0]["id"]]) for r in inputs],recheck=offline)
        if failed:
            data["incomplete"]=failed
        runner.put(prefix+"report.json",data,True)
        for name,func in (("Discovery.html",render),("Play.html",adaptive_play.render),
                          ("Catalogue.md",_catalogue),("Claims.csv",_csv),("Branches.md",branch_table)):
            write_private(DEST/(prefix+name),func(data))
        return data
    prefix="partial-" if partial else ""
    data=publish(results,prefix,False)
    fixed=list(_recheck(m,results,revision=runner.Revision.ADAPTIVE_EXAMPLES))
    publish(fixed,prefix+"examples-",True)
    if failed:
        runner.put("incomplete.json",failed,True)
        runner.put("partial-wire.json",[row[-1] for row in results],True)
        runner.put("partial-examples-wire.json",[row[-1] for row in fixed],True)
        print(runner.encode(dict(incomplete=failed,used=stats["cost"]+failed["cost"])))
    if not partial or failed:
        original=runner.base.DEST
        check(read(original/"coverage.json")==cov and read(original/"input.json")["stages"]==m["stages"])
        output=DEST/"paired" if partial else DEST
        extra=["--partial",str(DEST/"incomplete.json")] if failed else []
        for label,path,folder in (("live-v1","report.json",output),
                                  ("recheck-v2","recheck-report.json",output/"recheck")):
            adaptive_compare.main([str(original/path),str(DEST/(prefix+"report.json")),str(folder),
                                   "--baseline",label,*extra])
    return data


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    os.umask(0o077)
    export(parser.parse_args().partial)
