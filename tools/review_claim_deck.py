"""Freeze a private question-only holdout and reconcile two isolated reviews."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

import blind_claim_review as review


def read(path):
    return json.loads(path.read_bytes())


def write(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("x",encoding="utf-8") as f:
        path.chmod(0o600)
        json.dump(obj,f,ensure_ascii=False,indent=1)


def script_key():
    return review.fingerprint(Path(review.__file__).read_text(encoding="utf-8"))


def freeze(dest, cards, report, reviewed, start, end, count):
    if not (1 <= start <= end and 0 < count <= end-start+1):
        raise ValueError("Invalid review window")
    data = review.packet(cards,report,reviewed,start=start,end=end)
    dest.mkdir(mode=0o700,parents=True,exist_ok=False)
    for reviewer in ("A","B"):
        write(dest/reviewer/"input.json",data)
    write(dest/"frozen.json",dict(fingerprint=review.fingerprint(data),primary="A",
          independent="B",method="compare",count=count,policy=data["version"],script=script_key()))


def reconcile(dest):
    config = read(dest/"frozen.json")
    if (config["script"] != script_key() or config["policy"] != review.VERSION
            or (config["primary"],config["independent"]) != ("A","B")):
        raise ValueError("Changed review procedure")
    grades = []
    for reviewer in ("A","B"):
        data = read(dest/reviewer/"input.json")
        if (review.fingerprint(data) != config["fingerprint"]
                or data["policy"] != review.POLICY or data["instructions"] != review.GUIDE):
            raise ValueError("Changed evaluation packet")
        grades.append(read(dest/reviewer/"decisions.json"))
    results = review.compare(data,*grades,count=config["count"])
    lookup = {d["number"]:d for d in results}
    for grade in grades:
        checked = review.validate(data,grade)
        for n,row in checked.items():
            target = row["target"]
            if target in checked:
                wording = checked[target]["proposed"] or lookup[target]["question"]
                if row["proposed"] != wording:
                    raise ValueError(f"Inconsistent final wording for card {n}")
    # Never apply these judgments as responses, equivalence mappings or evidence.
    write(dest/"results.json",results)
    return dict(actions=dict(Counter(d["decision"] for d in results)),
                agreement=sum(d["decision"]==d["alternate"] for d in results),
                review=sum(d["review"] is not None for d in results))


def audit_targets(dest, earlier_decisions):
    """Post-review check only. A prior wording veto cannot become a swipe.

    The input contains explicit human card-quality decisions keyed by stable
    question ID, never factual responses. Keep this outside both blind packets.
    """
    results = read(dest/"results.json")
    earlier = dict(read(dest/"A"/"input.json")["earlier"])
    flags = []
    for row in results:
        target = row["target"]
        if target not in earlier:
            continue
        status = earlier_decisions.get(review.question_id(earlier[target]))
        if status != "Keep as a card":
            flags.append(dict(number=row["number"], target=target,
                              reason="review target" if not status else "prior wording declined"))
    write(dest/"target-check.json",flags)
    return flags


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    create=commands.add_parser("freeze")
    for key in ("dest","cards","report","reviewed"):
        create.add_argument(key,type=Path)
    for key in ("start","end","count"):
        create.add_argument("--"+key,type=int,required=True)
    commands.add_parser("compare").add_argument("dest",type=Path)
    audit=commands.add_parser("check-targets")
    audit.add_argument("dest",type=Path)
    audit.add_argument("decisions",type=Path)
    args=parser.parse_args()
    if args.command=="freeze":
        freeze(args.dest, read(args.cards),read(args.report),read(args.reviewed),
               args.start,args.end,args.count)
    elif args.command=="compare":
        print(json.dumps(reconcile(args.dest)))
    else:
        print(json.dumps(audit_targets(args.dest, read(args.decisions))))


if __name__ == "__main__":
    main()
