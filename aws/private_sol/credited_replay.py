"""Offline sensitivity check for exact name and title in separate fields.

This does not alter the model receipt, rank a question, or supply an inference.
Only a missing literal cue in a withheld inventory item is eligible. Verify the
complete title AND full contributor field in one row. Preserve punctuation.
"""
import argparse
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from html import escape
import os
import sys
import unicodedata
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import consolidation_run as run
from consolidation_run import check,engine,digest,read,DEST,encode
from discovery_report import write_private
from discovery_deck import _claim_key
from portfolio_review import safe


def norm(s):
    return " ".join(unicodedata.normalize("NFC",s).casefold().split())


def literal(c,rows):
    if (c["f"]!="work" or c["r"] not in {"interest","preference"} or c["c"]
            or c["b"]!="focus"):
        return
    for n in c["e"]:
        if type(n) is not int or not 1<=n<=len(rows):
            continue
        obj=rows[n-1].get("music",{})
        title=obj.get("title")
        if not safe(title,180) or not any(x.isalnum() for x in title):
            continue
        for field in ("artist","composer"):
            credit=obj.get(field)
            if not safe(credit) or not any(x.isalnum() for x in credit):
                continue
            for possessive in ("’s ","'s ","’ ","' "):
                if possessive in ("’ ","' ") and not credit.casefold().endswith("s"):
                    continue
                if norm(c["s"])==norm(credit+possessive+title):
                    return n,field,title


def proposals(initial,inventory):
    # An inferred title that failed an early literal check must never take
    # the place of another retained occurrence of the same proposition.
    seen={_claim_key(c) for c in initial._plan._claims.values()}
    extra={}
    for c in inventory:
        if initial._plan.exclusions.get(c["i"])!="focus clue absent from cited observations":
            continue
        match=literal(c,initial._state.cards)
        if not match:
            continue
        k=_claim_key(dict(subject=c["s"],form=c["f"],relation=c["r"]))
        if k in seen:
            continue
        seen.add(k)
        n,field,cue=match
        c["c"]=cue
        extra[c["i"]]=(n,field)
    return extra


def replay(partial=False):
    m=read(DEST/"input.json")
    with redirect_stdout(None):
        results=run.run(m,"replay",partial=partial)
    rows=[]
    history=[]
    for stage,r,initial,settled,wire in results:
        src=stage["id"]
        extra={}
        def frozen(p,s):
            value=run.checked(r,src,digest([engine.core.SOL,p,s]))
            extra.update(proposals(initial,value["inventory"]["claims"]))
            return value
        opened=engine.open_stage(deepcopy(stage),[] if src=="health" else history,m["owner"],
                    frozen,lambda:True,comparative=run.POLICY)
        check(wire==engine.compile_deck(opened,src,wire["revision"],wire["ticket"]))
        old=initial._plan._claims
        new=opened._plan._claims
        added=set(new)-set(old)
        check(set(old)<=set(new) and added<=set(extra))
        check(all(new[i]["internal_only"] for i in added))
        for i in sorted(added):
            n,field=extra[i]
            rows.append([stage["name"],i,new[i]["subject"],new[i]["relation"],n,field])
        if src not in ("health","combined"):
            history.append(settled)
    lines=["# Exact title and contributor check","",
           f"Offline only. {len(rows)} extra inventory proposals pass with both the complete credited name "
           "and the complete title in separate fields of the same observation. The original run "
           "withheld them. All branch deliveries and earlier answers remain fixed. "
           "A verified credit cannot establish a personal preference.","",
           "| Stage | Claim | Subject | Relation | Row | Contributor field |","|---|---|---|---|---|---|"]
    for row in rows:
        lines.append("| "+" | ".join(escape(str(v),quote=False).replace("|","&#124;") for v in row)+" |")
    prefix="partial-" if partial else ""
    write_private(DEST/(prefix+"Credits.md"),"\n".join(lines)+"\n")
    return dict(replayed=len(results),added=len(rows))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    os.umask(0o077)
    with patch("socket.socket.connect",side_effect=AssertionError("No network in replay")):
        print(encode(replay(parser.parse_args().partial)))
