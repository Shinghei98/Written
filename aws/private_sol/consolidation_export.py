"""Local owner reports. Only read frozen, request-bound simulation replies."""
import argparse
from contextlib import redirect_stdout
from html import escape
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import consolidation_run as runner
from consolidation_run import DEST, adaptive, base, check, digest, engine, read
from discovery_export import _csv, _verify_spending
from discovery_report import render, write_private
import adaptive_compare as comparison
import adaptive_export as old
import adaptive_play
import consolidation_report


def normalize(item,coverage):
    stage=old.normalized(item,coverage)
    first=item[2]
    by_id={c["id"]:c for c in stage["claims"]}
    groups=[]
    for n,g in first._plan.groups.items():
        claim=by_id[n]
        check(g["target"]==n and claim["status"]!="excluded")
        check(all(t in by_id and by_id[t]["status"]!="excluded" for t in g["members"]))
        groups.append(dict(g,id=n,subject=claim["subject"],relation=claim["relation"],
                           support=claim["support"],status=claim["status"]))
    stage["groups"]=groups
    scopes={g["target"]:g["scope"] for g in groups}
    check(all(scopes[e["claim"]] in {"personal","mixed"} for e in stage["effects"]))
    stage["group_proposals"]=sum(len(item[1]["result"][k]["groups"]) for k in ("plan","inventory"))
    return stage


def paired(label,before,after,folder,*,current="consolidated",baseline=None):
    oldrows=before["stages"]
    newrows=after["stages"]
    count=min(len(oldrows),len(newrows))
    check(count>0)
    a,b=dict(stages=oldrows[:count]),dict(stages=newrows[:count])
    result=comparison.compare(a,b)
    folder.mkdir(exist_ok=True,mode=0o700)
    check(folder.resolve()==folder and not folder.stat().st_mode & 0o077)
    page=comparison.render(result,a,b)
    desc=(f"Paired stages only ({count}). Previous = {label}. New = {current}. "
          "Unpaired stages and failed calls are excluded from every figure here.")
    page=page.replace("The baseline is the original live v1 run.",escape(desc,quote=False),1)
    page=page.replace("Across all stages","Across paired stages",1)
    if baseline is not None:
        result.update(baseline=baseline,new_label=current)
    write_private(folder/"Comparison.html",page)
    write_private(folder/"Comparison.csv",comparison.spreadsheet(result))
    result.update(previous_label=label,paired=count)
    write_private(folder/"comparison.json",json.dumps(result,ensure_ascii=False,allow_nan=False))
    return result


def write_reports(directory,prefix,data):
    """Render all private views from the same normalized, frozen stages."""
    for name,func in (("Discovery.html",render),("Play.html",adaptive_play.render),
                      ("Consolidated.html",consolidation_report.render),
                      ("Consolidated.md",consolidation_report.markdown),
                      ("Claims.csv",_csv),("Branches.md",old.branch_table)):
        write_private(directory/(prefix+name),func(data))


def export(partial=False):
    m=read(DEST/"input.json")
    cov=read(DEST/"coverage.json")
    stats=read(DEST/"metrics.json")
    check(m["simulation"] and stats["policy"]==m["selection"]==runner.POLICY.value
          and stats["manifest"]==digest(m) and (partial or stats["finished"]))
    for original in (adaptive.DEST,base.DEST):
        check(read(original/"coverage.json")==cov and read(original/"input.json")["stages"]==m["stages"])
    with redirect_stdout(None):
        results=runner.run(m,"replay",partial=partial)
    _verify_spending(results,stats)
    wires=[r[-1] for r in results]
    if not partial:
        check(len(results)==len(m["stages"]) and read(DEST/"wire.json")==wires)
        for pattern in ("live-receipt","hold","usage","ready"):
            check(len(list(DEST.glob(pattern+"-*.json")))==len(results))
    data=dict(partial=partial,stages=[normalize(r,cov[r[0]["id"]]) for r in results])
    check(all(len(s["claims"])==row["proposals"] and s["retained"]==row["claims"]
              for s,row in zip(data["stages"],stats["completed"],strict=True)))
    prefix="partial-" if partial else ""
    if partial:
        runner.put(prefix+"wire.json",wires,True)
    runner.put(prefix+"report.json",data,True)
    write_reports(DEST,prefix,data)
    comparison_dir=DEST/(prefix+"comparison")
    before=read(adaptive.DEST/"partial-report.json")
    paired("the preceding adaptive trial",before,data,comparison_dir)
    if not partial:
        paired("the last complete discovery trial",read(base.DEST/"report.json"),data,DEST/"discovery")
        paired("the preceding trial’s offline wording replay",read(adaptive.DEST/"partial-examples-report.json"),
               data,DEST/"wording")
    return dict(completed=len(results),cost=stats["cost"],
                proposed=sum(len(s["claims"]) for s in data["stages"]),
                retained=sum(s["retained"] for s in data["stages"]),
                groups=sum(len(s["groups"]) for s in data["stages"]),
                questions=sum(comparison.branches(s["wire"])["distinct_questions"] for s in data["stages"]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    os.umask(0o077)
    with patch("socket.socket.connect",side_effect=AssertionError("No network in replay")):
        print(export(partial=parser.parse_args().partial))
