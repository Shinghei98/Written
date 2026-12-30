"""Offline diagnostics for literal subject citations and distribution shifts.

Read the immutable study and change only the validation of an already
proposed, internal listening episode in a separate replay. Never change a
submitted request, a measured result, the graph or a user's answers.
"""
from contextlib import redirect_stdout
import argparse
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import breadth_run as study
import breadth_plan
from consolidation_results import clean
from discovery_deck import _claim_key
from discovery_report import write_private
from portfolio_review import safe


def playback_cue(c, cards):
    """Match a positive typed play count and the exact work on that same row.

    Never treats a skip/rating, a substring, an aggregate of multiple rows,
    or evidence of playback as proof of playing an instrument or enjoying it.
    """
    if (c["r"] != "experience" or not c["e"] or
            not c["v"].startswith("work episode|")):
        return None
    parts = c["v"].split("|")
    if len(parts)!=3 or parts[1] not in ("@title","@artist/title","@composer/title"):
        return None
    n=c["e"][0]
    if type(n) is not int or not 1<=n<=len(cards):
        return None
    row=cards[n-1]
    plays=row.get("music_activity",{}).get("plays")
    if type(plays) is not int or plays<1 or parts[2]!=str(plays):
        return None
    try:
        breadth_plan._resolve(parts[1],row)
    except ValueError:
        return None
    title=row.get("music",{}).get("title")
    if not safe(title,180) or not any(x.isalnum() for x in title):
        return None
    return n,plays


def replay_reader(stage, receipt, initial):
    src = stage["id"]
    cards = initial._state.cards
    changes={}
    original = initial._plan
    original_keys = {_claim_key(c) for c in original._claims.values()}
    def replay(prompt,schema):
        raw = study.checked(receipt,src,study.digest([study.engine.core.SOL,prompt,schema]))
        for c in raw["inventory"]["claims"]:
            if original.exclusions.get(c["i"]) != "unverified role cue":
                continue
            match=playback_cue(c,cards)
            if not match:
                continue
            decoded=breadth_plan._decode(c,cards)
            new_key=_claim_key(dict(subject=decoded["s"],relation=decoded["r"],form=decoded["f"]))
            if new_key in original_keys:
                continue
            original_keys.add(new_key)
            # A typed count proved the connection. Resolve the exact title
            # on the very same row for the existing excerpt verifier.
            changes[c["i"]]=match
            c["v"]=c["v"].rsplit("|",1)[0]+"|@title"
        return raw
    if not any(x=="unverified role cue" for x in original.exclusions.values()):
        return None
    # Use the same prompt state as the live request and revalidate through
    # the full pipeline. No newly admitted finding reaches another stage.
    return replay,changes


def audit(partial=False):
    folder=study.DEST
    prefix="partial-" if partial else ""
    m=study.read(folder/"input.json")
    with redirect_stdout(None):
        verified=study.run(m,"replay",partial=partial)
    fixed=[]
    rows=[]
    for stage,receipt,initial,settled,wire in verified:
        result=replay_reader(stage,receipt,initial)
        src=stage["id"]
        if result:
            provide,changes=result
            new=study.engine.open_stage(stage,[] if src=="health" else fixed,m["owner"],provide,
                                        lambda:True,comparative=study.POLICY)
            study.check(study.engine.compile_deck(new,src,wire["revision"],wire["ticket"])==wire)
            before=initial._plan._claims
            after=new._plan._claims
            study.check(set(before)<=set(after) and set(after)-set(before)<=set(changes))
            for i in sorted(set(after)-set(before)):
                c=after[i]
                study.check(c["internal_only"] and c["form"]=="work" and c["relation"]=="experience")
                rows.append((stage["name"],i,c["subject"],*changes[i]))
        if src not in ("health","combined"):
            fixed.append(settled)
    output=["# Playback evidence review","",
        f"Offline replay found {len(rows)} additional eligible proposals for possible listening experiences. "
        "These are withheld in the live results. No card or original answer changed. "
        "The replay did not forward these proposals to later calls.","",
        "This check requires Sol to have cited a complete work by field reference, with the exact "
        "positive play count from that same observation. It does not apply to inferred titles or "
        "combined counts. The observation shows recorded playback. It cannot establish who listened, "
        "a personal preference, a habit or performing the music.","",
        "| Stage | ID | Proposed subject | Row | Recorded plays |","|---|---:|---|---:|---:|"]
    output.extend("| "+" | ".join(clean(str(v)) for v in row)+" |" for row in rows)
    write_private(folder/(prefix+"Playback.md"),"\n".join(output)+"\n")
    return {"verified":len(verified),"extra":len(rows)}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    args=parser.parse_args()
    os.umask(0o077)
    with patch("socket.socket.connect",side_effect=AssertionError("No network in replay")):
        print(audit(args.partial))
