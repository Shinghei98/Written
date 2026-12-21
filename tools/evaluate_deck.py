"""Time a cold run from Personality to the one completed, post-filtered deck.
Inputs and outputs contain only temporary ordinal IDs, counts and timings.
No profile text, user responses, file names or account identifiers are required.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from collections import Counter
from hashlib import sha256

ORDER = ("location","apple_calendar","google_calendar","outlook_calendar",
         "apple_music+music_library","youtube","prime_video","health","photos",
         "amazon","duolingo","twitter","steam","chatgpt")


def _require(value):
    if not value:
        raise ValueError("Incomplete or inconsistent cold evaluation")


def _ms(seconds):
    _require(type(seconds) in (int,float) and math.isfinite(seconds))
    return round(1000*seconds)


def _ids(values):
    _require(type(values) is list and len(set(values))==len(values))
    _require(all(type(x) is int and x>0 for x in values))
    return values


FIRST_DECK_MINIMUM = 30
FIRST_VISIBLE_TARGET_MS = 30_000
SWIPE_MS = 2_000


def evaluate(deliveries):
    """Ignore intermediate candidates, including full-sized historical previews."""
    _require(deliveries and deliveries[-1]["sealed"] is True
             and all(d["sealed"] is False for d in deliveries[:-1]))
    arrivals=[(_ms(d["seconds"]),_ids(d["ids"])) for d in deliveries]
    _require(all(t>=0 for t,_ in arrivals) and arrivals==sorted(arrivals,key=lambda a:a[0]))
    end, ids = arrivals[-1]
    opened = len(ids) >= FIRST_DECK_MINIMUM
    fast = opened and end < FIRST_VISIBLE_TARGET_MS
    swipes = [dict(seconds=(end + n*SWIPE_MS)/1000, id=q)
              for n,q in enumerate(ids, 1)] if opened else []
    return dict(passed=fast, first_under_30s=fast, continuous=opened,
                first_visible_s=end/1000 if opened else None,
                initial_cards=len(swipes), swipe_period_s=SWIPE_MS/1000, seal_s=end/1000,
                swiped=len(swipes), final_cards=len(ids),
                closed_s=swipes[-1]["seconds"] if opened else None,
                deferred_cards=len(ids)-len(swipes), swipes=swipes, deliveries=[deliveries[-1]])


def read_live(path,delivery_s,*,paste_s=0):
    """Only post-filtered final cards count toward the opening milestone."""
    rows=[json.loads(row) for row in path.read_text().splitlines()]
    start=rows[0]
    _require(start["event"]=="start" and start["cache_at_start"]==0 and start["sources"]==15)
    schedule=start["schedule"]
    _require(tuple(schedule)==ORDER and list(schedule.values())==sorted(schedule.values()))
    _require([r["steps"] for r in rows if r["event"]=="connections"]==list(range(1,len(ORDER)+1)))
    _require(rows[-1]["event"]=="complete" and any(r["event"]=="attempt" for r in rows))
    _require(0<=delivery_s and math.isfinite(delivery_s) and 0<=paste_s and math.isfinite(paste_s))
    handoff,=[r["t"] for r in rows if r["event"]=="handoff"]
    seal,=[r for r in rows if r["event"]=="seal"]
    _require(seal["photos"]["missing"]==0 and seal["retained"]>0 and seal["claims"]>0)
    last=schedule["chatgpt"]
    candidates=_ids(seal["ids"])
    _require(seal["count"]==len(candidates) and seal["t"]>=max(last,handoff))
    attempts=[r for r in rows if r["event"]=="attempt"]
    totals={}
    for key in ("input_tokens","cached_input_tokens","output_tokens"):
        values=[r.get("usage",{}).get(key) for r in attempts]
        totals[key]=sum(values) if all(type(n) is int and n>=0 for n in values) else None
    metadata=dict(photos=seal["photos"]["uploaded"],sources=start["sources"],model=start["model"],
                  retained=seal["retained"],inputs=seal["inputs"],cache_at_start=0,
                  reader_calls=len(attempts),token_usage=totals,worker_seal_s=seal["t"],
                  worker_after_last_s=round(seal["t"]-last,3))
    if "playable_ids" not in seal:
        return dict(**metadata,passed=False,status="missing_playable_snapshots",first_visible_s=None,
                    continuous=None,final_candidates=seal["count"])
    playable=_ids(seal["playable_ids"])
    _require(set(playable)<=set(candidates))
    result=evaluate([dict(seconds=round(seal["t"]-last+paste_s+delivery_s,3),
                          ids=playable, sealed=True, full=True)])
    first=result["first_visible_s"]
    return dict(**result,**metadata,status="simulated",assumed_delivery_s=delivery_s,
                assumed_paste_s=paste_s,verified_first_s=None if first is None else round(first-delivery_s,3))


def summary(result):
    return {k:v for k,v in result.items() if k not in ("swipes","deliveries")}


def evidence_parity(previous, current):
    """Read receipts after the seal. Model-generated observations may differ.
    Compare actual input IDs, recorded actions, dates, contexts and source bytes.
    """
    def load(path):
        return json.loads(path.read_bytes())
    def identities(folder):
        frozen=load(folder/"sealed/freeze.json")
        path=folder/"sealed/predictions.json"
        _require(frozen["prediction_sha256"]==sha256(path.read_bytes()).hexdigest())
        doc=load(path)
        evidence=doc["evidence"]
        _require(len(evidence)==frozen["evidence_count"])
        keys={c["id"] for c in evidence}
        _require(len(keys)==len(evidence))
        _require(all(q["bindings"] and q["evidence_ids"] and set(q["evidence_ids"])<=keys
                     for q in doc.get("questions",[])))
        def key(c):
            out=[c[k] for k in ("stable_id","source","action","date","event")]
            if c.get("photo"):
                out.extend([c["image_sha256"],c["scan"]["metadata"],c["scan"]["kind"]])
            else:
                out.append(c.get("original_context",c["context"]))
            return sha256(json.dumps(out,sort_keys=True).encode()).digest()
        files=load(folder/"export/photo-receipt.json")
        _require(not files.get("missing"))
        return Counter(map(key,evidence)),files["files"],frozen["inputs"]["screening"]
    before,old,screen=identities(previous)
    after,new,now=identities(current)
    changed=sum(old.get(k)!=new.get(k) for k in old.keys()|new.keys())
    lost,added=sum((before-after).values()),sum((after-before).values())
    return dict(unchanged=not changed and not lost and not added and screen==now,
                lost=lost,added=added,changed_uploads=changed,matching_screening=screen==now)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("trace",type=Path)
    ap.add_argument("--delivery-s",type=float,default=1.0,help="Additional publication and phone latency allowance per batch")
    ap.add_argument("--paste-s",type=float,default=0,help="Time from tapping Paste to the ChatGPT connection appearing in the trace")
    ap.add_argument("--out",type=Path,help="Private ordinal-only trace for Swift and SQL checks")
    ap.add_argument("--reference",type=Path,help="Earlier sealed folder's parent, for the same source snapshot")
    args=ap.parse_args()
    result=read_live(args.trace,args.delivery_s,paste_s=args.paste_s)
    if args.reference:
        current,=[path.parent for path in args.trace.parent.glob("run-*/sealed")]
        result["evidence"]=evidence_parity(args.reference,current)
        result["passed"] &= result["evidence"]["unchanged"]
    if args.out:
        args.out.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(summary(result),indent=2))
    raise SystemExit(0 if result["passed"] else 1)
