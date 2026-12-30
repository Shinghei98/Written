"""Private, versioned discovery breadth study. Only submit can call Sol."""
import argparse
import math
import os
from pathlib import Path
import sys
from time import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import adaptive_run as adaptive
import consolidation_run as previous
from adaptive_run import (BASE,Revision,base,bench,anchor_reader,engine,digest,read,
                          checked,check,encode)

DEST=BASE.parent/"breadth"
POLICY=Revision.BREADTH
EMPTY=dict(plan=dict(claims=[],links=[],groups=[],questions=[],note="Dry run."),
           inventory=dict(claims=[],links=[],groups=[]),annotations=[])
MAX_TRIAL_USD=3.0


def put(name,data,update=False):
    base.save(name,data,update=update,directory=DEST)


def freeze():
    """Rebuild the screened projection and require the identical prior input."""
    import discovery_inputs
    sys.path.append(str(BASE.parents[1]/"dual-anchors"))
    manifest,coverage=discovery_inputs.build()
    check(manifest["simulation"] is True and time()<manifest["expires"])
    check(dict(manifest,selection=adaptive.POLICY.value)==read(adaptive.DEST/"input.json"),
          "Different screened input")
    check(coverage==read(adaptive.DEST/"coverage.json"),"Different evidence coverage")
    check(dict(manifest,selection=previous.POLICY.value)==read(previous.DEST/"input.json"),
          "Previous consolidated input differs")
    check(coverage==read(previous.DEST/"coverage.json"),"Previous consolidated coverage differs")
    manifest=dict(manifest,selection=POLICY.value)
    DEST.mkdir(mode=0o700,exist_ok=True)
    check(DEST.resolve()==DEST and DEST.stat().st_mode & 0o077==0)
    for filename,obj in (("input.json",manifest),("coverage.json",coverage)):
        if not (DEST/filename).exists():
            put(filename,obj)
        check(read(DEST/filename)==obj,"Different discovery study")
    return manifest


def _amount(value):
    return (type(value) in (int,float) and math.isfinite(value)
            and bench.CEILING<=value<=MAX_TRIAL_USD)


def ceiling(binding):
    path=DEST/"budget.json"
    if not path.exists():
        return bench.CEILING
    saved=read(path)
    check(set(saved)=={"binding","usd"} and saved["binding"]==binding and _amount(saved["usd"]),
          "Invalid trial allowance")
    return saved["usd"]


def authorize(manifest,amount):
    """Bind this one override to a sealed simulation. The app cap never changes."""
    check(manifest["simulation"] is True and manifest["selection"]==POLICY.value
          and manifest==read(DEST/"input.json") and _amount(amount))
    binding=digest(manifest)
    if not (DEST/"budget.json").exists():
        put("budget.json",dict(binding=binding,usd=amount))
    check(ceiling(binding)==amount,"Existing trial allowance differs")


def _trial():
    return adaptive.Trial(BASE,DEST,POLICY,EMPTY,ceiling)


def receipt(i,source,prompt,schema,binding,spent,current,stream,clock,submit):
    return adaptive.receipt(i,source,prompt,schema,binding,spent,current,stream,clock,submit,
                            trial=_trial())


def run(m,mode,*,partial=False):
    return adaptive.run(m,mode,partial=partial,trial=_trial())


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("check","submit","replay"))
    parser.add_argument("--authorized-ceiling",type=float)
    parser.add_argument("--partial",action="store_true")
    args=parser.parse_args(argv)
    check(not args.partial or args.mode=="replay")
    if args.authorized_ceiling is not None:
        check(args.mode=="submit" and _amount(args.authorized_ceiling))
    manifest=read(DEST/"input.json") if args.mode=="replay" else freeze()
    if args.authorized_ceiling is not None:
        authorize(manifest,args.authorized_ceiling)
    run(manifest,args.mode,partial=args.partial)


if __name__=="__main__":
    os.umask(0o077)
    main()
