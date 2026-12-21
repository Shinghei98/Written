"""Post-freeze topic comparison. The matcher receives only the two active vocabularies."""
from collections import Counter
from pathlib import Path
import argparse
import os

import concise_profile as cp
import concept_replay as cr
import topic_taxonomy as tx
from topic_review_report import generate
from written_ontology.sol_questions import _norm

def match(source, target, dest):
    """Only count identical archived subject names. Near matches need human review."""
    labels = {_norm(d["subject"]): n for n, d in target.items()}
    if len(labels) != len(target):
        raise ValueError("Ambiguous target identity")
    rows = []
    for n, item in source.items():
        identity = labels.get(_norm(item["subject"]), 0)
        rows.append(dict(id=n, target=identity, scope="same" if identity else "none"))
    return rows


def read_prior(prior, rows, fingerprint):
    lock = cr.recall.load(prior/"freeze.json")
    if (lock["input"] != fingerprint or lock["claims"] != cp.digest(rows)
        or lock["output"] != cr.recall.sha(prior/"new.json")
        or lock["artifacts"]["decisions.json"] != cr.recall.sha(prior/"decisions.json")):
        raise ValueError("Baseline or evidence changed")
    return cr.recall.load(prior/"decisions.json")


def active(items):
    return {d["id"]:d for d in items if d["status"] in ("inferred","ask")}


def summarize(matches, source, target):
    return dict(scopes=dict(Counter(r["scope"] for r in matches)),
                transitions=dict(Counter(source[r["id"]]["status"]+" to "+
                (target[r["target"]]["status"] if r["target"] else "absent") for r in matches)))


def describe(d):
    if not d:
        return "No active equivalent"
    label = "Inferred" if d["status"]=="inferred" else "Question"
    return f"{d['subject']} · {label} #{d['id']}"


def changes(matches,source,target,*,reverse=False):
    result=[]
    for r in matches:
        left,right=source[r["id"]],target.get(r["target"])
        before,after=(right,left) if reverse else (left,right)
        if reverse and right:
            continue
        scope = {"same":"Equivalent subject.", "broader":"Folded into a broader subject.",
                 "narrower":"Only a narrower subject remains.", "none":"No exact name match."}[r["scope"]]
        if reverse:
            scope = "New active subject."
        text = after["why"] if after else "Earlier evidence remains available in the frozen inventory."
        refs = (" Previous claim ranks "+", ".join(str(i) for i in before["refs"])+"."
                if before else "")
        result.append(dict(before=describe(before),after=describe(after),note=scope+" "+text+refs))
    return result


def render(out,rows,before,decisions,deck,diff,review=()):
    after=active(decisions)
    prompts={q["id"]:q["question"] for q in deck["questions"]}
    gates={q["question"]:prompts[q["requires_yes"]] for q in deck["questions"]
           if q.get("requires_yes")}
    notes=changes(diff["reverse"],after,before,reverse=True)+changes(diff["forward"],before,after)
    tagged=[dict(d,gate=gates.get(d["question"])) for d in decisions]
    was=Counter(d["status"] for d in before.values())
    now=Counter(d["status"] for d in after.values())
    scopes=diff["prior"]["scopes"]
    overview=[
        f'The previous run had {was["inferred"]} inferences and {was["ask"]} questions. '
        f'This run has {now["inferred"]} inferences and {now["ask"]} questions, '
        f'including {len(gates)} follow-ups.',
        f'Of {len(before)} prior subjects, a separate name comparison found '
        f'{scopes.get("same",0)} equivalent, {scopes.get("broader",0)} broader, '
        f'{scopes.get("narrower",0)} narrower and {scopes.get("none",0)} with no active match. '
        'Several former questions can map to the same broader subject. These are estimates of topic coverage.',
        'Comparison includes the earlier topics and newly active subjects. '
        'In the evidence ratings, a stronger rival explanation weakens the case for personal interest.',
    ]
    generate(out,tagged,rows,list(review)+notes,overview=overview)


def compare(path, dest, prior, report, snapshot, out):
    if dest.resolve()==prior.resolve() or report.resolve() in (dest.resolve(),prior.resolve()):
        raise ValueError("Separate the three directories")
    deck=tx.locked(path,dest,snapshot)
    rows,fp=cp.frozen(path)
    decisions=cr.recall.load(dest/"decisions.json")
    before=active(read_prior(prior,rows,fp))
    after=active(decisions)
    hashes = {str(p):cr.recall.sha(p/"freeze.json") for p in (prior,dest)}
    forward=match(before,after,report)
    reverse=match(after,before,report)
    if any(cr.recall.sha(Path(p)/"freeze.json") != value for p,value in hashes.items()):
        raise ValueError("Comparison input changed")
    diff=dict(inputs=hashes,forward=forward,reverse=reverse,
              prior=summarize(forward,before,after),current=summarize(reverse,after,before))
    cr.write(report/"matches.json",diff)
    render(out,rows,before,decisions,deck,diff)
    return diff


if __name__ == "__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("frozen","current","prior","report","html"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--snapshot",type=Path)
    args=parser.parse_args()
    result=compare(args.frozen,args.current,args.prior,args.report,args.snapshot,args.html)
    print(result["prior"],result["current"])
