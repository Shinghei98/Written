"""Exact wording comparison after a blind run. Cannot modify a frozen report."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
from hashlib import sha256
import os

import concept_replay as cr
import run_sol_analysis as sol
from written_ontology import sol_questions as sq
from written_ontology.sol_pipeline import _json


def align(old,new,dest):
    old_cards=old["questions"]
    questions={i:q for i,q in enumerate(new["questions"],1)}
    claims={i:c for i,c in enumerate(new["claims"],1)}
    qtext={sq._norm(q["question"]):n for n,q in questions.items()}
    if len(qtext)!=len(questions):
        raise ValueError("Repeated question")
    decisions={}
    for no,card in enumerate(old_cards,1):
        match=qtext.get(sq._norm(card["question"]))
        if match:
            decisions[no]=dict(choice="Same", match=match, reason="The same question remains.")
        else:
            decisions[no]=dict(choice="No match", match=0, reason="No exact wording match.")
    previous=[]
    prior=defaultdict(list)
    for no,q in enumerate(old_cards,1):
        d=decisions[no]
        m,choice=d["match"],d["choice"]
        target=None
        if choice=="Claim only":
            message=f"Claim #{m} · "+claims[m]["label"]
        elif choice=="No match":
            message=""
        else:
            target=m
            prior[m].append(str(no))
            message=questions[m]["question"]
        previous.append(dict(number=no,question=q["question"],status=choice,target=target,
                             new_text=message,reason=d["reason"]))
    fresh=[dict(number=n,question=q["question"],prior=", ".join(prior[n]),reason=q["reason"])
           for n,q in questions.items()]
    full=[dict(number=n,label=c["label"],kind=c["kind"],confidence=c["confidence"],
               reason=c["reason"],event_count=c["event_count"],source_count=c["source_count"],
               ids=", ".join(c["ids"])) for n,c in claims.items()]
    return dict(previous=previous,fresh=fresh,claims=full)


def compare_after_freeze(folder,dest,delivered):
    freeze=cr.recall.load(dest/"freeze.json")
    cards,_=cr.snapshot(folder)
    if (cr.recall.sha(dest/"new.json")!=freeze["output"]
            or sha256(_json(cards).encode()).hexdigest()!=freeze["input"]):
        raise ValueError("Different frozen inventory")
    before=cr.baseline(folder,delivered)
    after=cr.recall.load(dest/"new.json")
    report=align(before,after,dest)
    if cr.recall.sha(dest/"new.json")!=freeze["output"]:
        raise ValueError("Changed during comparison")
    cr.write(dest/"aligned.json",report)
    return {"prior":dict(Counter(r["status"] for r in report["previous"])),
            "new_without_match":sum(not r["prior"] for r in report["fresh"])}


def as_card_rows(report,old,new):
    """Retain many-to-one refocusing. A related claim is never a new card."""
    rows=[]
    statuses={"Same":"same","Reworded":"reworded","Refocused":"refocused",
              "Claim only":"claim","No match":"previous"}
    used=set()
    for n,(a,d) in enumerate(zip(old,report["previous"],strict=True),1):
        if d["number"]!=n or d["question"]!=a["question"]:
            raise ValueError("Different prior question")
        b=None
        if d["target"] is not None:
            b=sol._resolve(new,d["target"])
            if b["question"]!=d["new_text"]:
                raise ValueError("Changed target")
            used.add(b["id"])
        text=d["reason"]
        if d["status"]=="Claim only":
            text=d["new_text"]+" · "+text
        shared=0 if b is None else len(set(a["evidence_ids"]).intersection(b["evidence_ids"]))
        rows.append(dict(status=statuses[d["status"]],old_id=a["id"],
                         new_id=b["id"] if b else None,shared=shared,related=[],note=text))
    rows.extend(dict(status="new",old_id=None,new_id=q["id"],shared=0,related=[])
                for q in new if q["id"] not in used)
    return rows


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ("folder","dest","delivered"):
        parser.add_argument(field,type=Path)
    args=parser.parse_args()
    print(_json(compare_after_freeze(args.folder,args.dest,args.delivered)))
