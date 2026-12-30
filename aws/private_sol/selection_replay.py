"""Offline sensitivity audit. Hold each recorded prior context fixed.

No provider, no reservations, no reordering of source imports. Always settle
the original votes for the next prompt, even if today's policy would change
the current source. A changed path is a local counterfactual only.
"""
import argparse
from collections import Counter
from html import escape
import os
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parent))
from compare_run import read, checked, digest, check, encode, engine
from comparative_selection import Revision
from report import article, question, HEADER


def replay(folder):
    m=read(folder/"input.json")
    s=read(folder/"live-state.json")
    metrics=read(folder/"metrics.json")
    check(s["manifest"]==digest(m) and s["simulation"] is m["simulation"] is True)
    check(metrics.get("policy") in ("comparative", Revision.INITIAL.value))
    check(len(s["decisions"])==len(metrics["completed"])==len(s["costs"]))
    history, wire, log, sections, nav = [], [], [], [], []
    revisions = (Revision.INITIAL, Revision.CURRENT)
    total = Counter()
    for i, answers in enumerate(s["decisions"]):
        stage=m["stages"][i]
        src=stage["id"]
        receipt=read(folder/f"live-receipt-{i}.json")
        check(receipt["cost"]==s["costs"][i])
        def verify(prompt,schema):
            return checked(receipt,src,digest([engine.core.SOL,prompt,schema]))
        original, updated = [engine.open_stage(stage,history,m["owner"],verify,
                              lambda:True,comparative=v) for v in revisions]
        check(all(a=="yes" for a in answers))
        settled=engine.finish(original, answers)
        if src not in ("health","combined"):
            history.append(settled)
        raw=[a["question"] for a in settled._state.history[settled._state.inherited_answers:]]
        wire.append(engine.compile_deck(updated,src,digest([i,receipt["stamp"]]),str(uuid4())))
        cursor=updated
        items, new=[],[]
        while cursor._state.queue:
            new.append(question(cursor._state))
            block,pivot=article(cursor,len(new))
            total["pivots"]+=int(pivot)
            items.append(block)
            cursor=engine.advance(cursor,"yes")
        changed=raw!=new
        total.update(dict(stages=1,changed=int(changed),cards=len(new),empty=int(not new)))
        log.append(dict(source=src,original=raw,current=new,changed=changed,
                        originalExclusions=original._plan.exclusions,exclusions=updated._plan.exclusions))
        name=escape(stage["name"])
        nav.append(f'<a href="#s{i}">{name}</a>')
        tag="Changed in replay" if changed else "Same Yes path"
        before=" ".join(escape(q) for q in raw) or "No playable question."
        sections.append(f'<section id="s{i}"><h2>{i+1}. {name}</h2><small>{tag}</small>'
                        f'<p>Live path · {before}</p>'+("".join(items) or "<p>No question available.</p>")+
                        '<a href="#">Back to all sources</a></section>')
    if metrics["finished"]:
        check(len(m["stages"])==len(wire) and s["status"]=="complete")
    heading=HEADER.split("<body>")[0]+"""<body><small>Written / Offline replay</small>
<h1>Rechecking the same proposals</h1>
<p>This replay evaluates each source independently with the original Sol response and the same prior
simulated answers. It tests the updated selection rules without new model calls.
Later sources still see the original run’s history. They do not see changes made by the replay.
All questions below were written by Sol. The tables show each choice on a simulated Yes path.
Health remains separate.</p>"""
    (folder/"Recheck.html").write_text(heading+"<nav>"+"".join(nav)+"</nav>"+"".join(sections)+"</body></html>")
    (folder/"recheck-wire.json").write_text(encode(wire))
    (folder/"recheck.json").write_text(encode(log))
    return dict(total)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    os.umask(0o077)
    print(encode(replay(parser.parse_args().folder.resolve())))
