"""Randomize two frozen interviews by stage for independent offline review.

Share pairs.json only with the reviewer. Neither file may leave the private
workspace. No inference, provider, actual votes, import or credentials needed.
"""
import argparse
import json
import os
from pathlib import Path
import secrets


def sequence(wire):
    cards = {c["id"]: c for c in wire["nodes"]}
    pos = wire["root"]
    visited = set()
    result = []
    while pos:
        if pos in visited or len(result)>=wire["limit"]:
            raise ValueError("Unplayable graph")
        visited.add(pos)
        card = cards[pos]
        result.append(dict(question=card["question"], reason=card["why"],
            next={ch:cards[n]["question"] if n else None for ch,n in card["next"].items()}))
        pos = card["next"]["yes"]
    alternatives = [dict(question=c["question"],reason=c["why"])
                    for n,c in cards.items() if n not in visited]
    return dict(sequence=result, alternatives=alternatives)


def pairs(first, second, choose=secrets.randbelow):
    if len(first)!=len(second) or not first:
        raise ValueError("Stage count mismatch")
    examples, answers = [], []
    for a,b in zip(first,second):
        if a["source"]!=b["source"]:
            raise ValueError("Source order mismatch")
        x,y = sequence(a),sequence(b)
        label = "AB"[choose(2)]
        examples.append(dict(source=a["source"], A=y if label=="A" else x, B=x if label=="A" else y))
        answers.append(label)
    return examples, answers


if __name__=="__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("first",type=Path)
    args.add_argument("second",type=Path)
    args.add_argument("destination",type=Path)
    args.add_argument("--start",type=int,default=0)
    args.add_argument("--stop",type=int)
    cfg=args.parse_args()
    os.umask(0o077)
    interval=slice(cfg.start,cfg.stop)
    examples, answers=pairs(json.loads(cfg.first.read_bytes())[interval],
                            json.loads(cfg.second.read_bytes())[interval])
    cfg.destination.mkdir(mode=0o700)
    for f, data in [("pairs.json", examples),("key.json",answers)]:
        with (cfg.destination/f).open("x") as stream:
            json.dump(data, stream,ensure_ascii=False,indent=2)
