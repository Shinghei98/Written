"""Local, simulated all-Yes benchmark. --verify is offline; --submit explicitly spends.

Each exclusive hold is durable before the single provider attempt. A missing
receipt after reservation stops the run, including after restart. Completed
stages replay locally. No upload, user session or worker is touched.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from time import perf_counter, time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in (
    "aws/private_sol", ".", "tools", "semantic/src", "aws/campus", "aws/campus/inference",
    "aws/campus/profile", "aws/experiments/nova",
)]
import engine
import anchor_reader
from comparative_selection import Revision
from portfolio_review import digest, check, encode

BASE = ROOT / "out/private-sol-release/sim"
OUT = BASE.parent / "comparative"
CEILING = 2.0


def read(path):
    check(path.resolve() == path and path.is_file())
    return anchor_reader._decode(path.read_bytes())


def write(path, value, *, update=False):
    check(path.parent == OUT and OUT.resolve() == OUT and not path.is_symlink())
    tmp = OUT / uuid4().hex if update else path
    with tmp.open("xb") as stream:
        stream.write(encode(value).encode())
        stream.flush()
        os.fsync(stream.fileno())
    if update:
        os.replace(tmp, path)
    directory = os.open(OUT, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def elapsed(start):
    return (perf_counter() - start) * 1000


def evidence(prompt, source):
    _, marker, raw = prompt.partition("Untrusted JSON data follows:\n\n")
    check(marker)
    packet = anchor_reader._decode(raw)
    if source == "health":
        check(not packet["source_leads"] and not packet.get("earlier_answers") and not packet["testimony"])
    else:
        check('"health"' not in encode(packet))
    return digest(packet["records"])


def checked(receipt, source, stamp):
    check(receipt["source"] == source and receipt["stamp"] == stamp
          and receipt["checksum"] == digest(receipt["result"]))
    usage = receipt["usage"]
    i, o = usage["input_tokens"], usage["output_tokens"]
    check(type(i) is int and type(o) is int and min(i, o) >= 0 and receipt["cost"] == engine.price(i, o))
    return deepcopy(receipt["result"])


def simulate(stage, history, manifest, reader, revision, ticket, *, comparative):
    start = perf_counter()
    source = stage["id"]
    cursor = engine.open_stage(deepcopy(stage), [] if source == "health" else history,
                               manifest["owner"], reader, lambda: time() < manifest["expires"],
                               comparative=comparative)
    wire = engine.compile_deck(cursor, source, revision, ticket)
    check(len(encode(wire).encode()) < 4_000_000)
    preparation = elapsed(start)
    nodes = {n["id"]: n for n in wire["nodes"]}
    pos = wire["root"]
    answers, swipes = [], []
    shown = cursor
    while pos:
        check(len(answers) < wire["limit"] and shown._state.queue)
        then = perf_counter()
        pos = nodes[pos]["next"]["yes"]
        shown = engine.advance(shown, "yes")
        swipes.append(elapsed(then))
        answers.append("yes")
    check(not shown._state.queue and not shown._state.rejected)
    then = perf_counter()
    settled = engine.finish(cursor, answers)
    if source not in ("health", "combined"):
        history.append(settled)
    return answers, dict(personality=source == "combined", abstained=not answers,
                         preparationMs=preparation, swipeMs=swipes, commitMs=elapsed(then))


def baseline():
    manifest = read(BASE / "input.json")
    initial, state = read(BASE / "state.json"), read(BASE / "live-state.json")
    stages = manifest["stages"]
    check(initial["manifest"] == state["manifest"] == digest(manifest) == initial["revision"])
    check(initial["simulation"] is state["simulation"] is manifest["simulation"] is True)
    check(initial["expires"] == state["expires"] == manifest["expires"] and time() < manifest["expires"])
    check(stages and len(stages) == len(initial["sources"]) == len(state["decisions"]) == len(state["costs"])
          and len({s["id"] for s in stages}) == len(stages) and stages[-1]["id"] == "combined"
          and initial["status"] == "available" and state["status"] == "complete")
    check(initial["sources"] == state["sources"] == [dict(id=s["id"], name=s["name"]) for s in stages])
    history, verified = [], []
    for i, stage in enumerate(stages):
        prior = read(BASE / f"live-receipt-{i}.json")
        receipt_data = {}

        def replay(prompt, schema):
            check(not receipt_data)
            stamp = digest([engine.core.SOL, prompt, schema])
            receipt_data.update(records=evidence(prompt, stage["id"]))
            return checked(prior, stage["id"], stamp)

        answers, row = simulate(stage, history, manifest, replay, initial["revision"], str(uuid4()),
                                comparative=False)
        check(receipt_data and answers == state["decisions"][i] and prior["cost"] == state["costs"][i])
        verified.append(dict(**receipt_data, replayMs=row["preparationMs"], cost=prior["cost"]))
    return manifest, initial, verified


def attempt(i, source, prompt, schema, stamp, binding, spent, valid):
    cap = 14000 if source == "combined" else 9000
    hold = OUT / f"hold-{i}.json"
    target = OUT / f"live-receipt-{i}.json"
    if hold.exists() or target.exists():
        prior = read(hold)
        check(prior["stamp"] == stamp and prior["manifest"] == binding and target.exists(),
              "Unsettled hold. A second submission is forbidden.")
        return read(target), True

    reserved = []

    def reserve(*, model, image_count, body_bytes, max_output_tokens):
        upper = engine.price(body_bytes + 2048, max_output_tokens)
        check(not reserved and model == engine.core.SOL and image_count == 0
              and max_output_tokens == cap and spent + upper <= CEILING and valid())
        write(hold, dict(stamp=stamp, manifest=binding, maximum=upper, spent=spent))
        reserved.append(upper)
        return valid()

    check(valid())
    result, usage = anchor_reader.call(prompt, schema, model=engine.core.SOL, transport="api",
        saved_project=True, timeout=360, max_output_tokens=cap, reserve=reserve)
    cost = engine.price(usage["input_tokens"], usage["output_tokens"])
    receipt = dict(source=source, stamp=stamp, result=result, checksum=digest(result), usage=usage, cost=cost)
    write(target, receipt)
    check(reserved and cost <= reserved[0] and spent + cost <= CEILING)
    return receipt, False


def run(manifest, initial, verified):
    OUT.mkdir(exist_ok=True, mode=0o700)
    check(OUT.resolve() == OUT and OUT.stat().st_mode & 0o077 == 0)
    frozen = OUT / "input.json"
    binding = digest(manifest)
    if not frozen.exists():
        write(frozen, manifest)
    check(digest(read(frozen)) == binding)
    state = deepcopy(initial)
    check(not state["costs"] and not state["decisions"])
    # Never continue with a different local route from the one that produced
    # previous answers, even when the provider prompt is unchanged.
    policy_file = OUT / "policy.json"
    if not policy_file.exists():
        revision = Revision.INITIAL if any(OUT.glob("hold-*.json")) else Revision.CURRENT
        write(policy_file,dict(revision=revision.value))
    revision = Revision(read(policy_file)["revision"])
    metrics = dict(completed=[], finished=False, policy=revision.value)
    history = []
    for i, stage in enumerate(manifest["stages"]):
        source = stage["id"]
        spent = sum(state["costs"])
        prior = verified[i]
        file = OUT / f"timing-{i}.json"
        receipt, timing = {}, {}
        ticket = str(uuid4())

        def read_model(prompt, schema):
            check(not receipt)
            stamp = digest([engine.core.SOL, prompt, schema])
            records = evidence(prompt, source)
            check(records == prior["records"], "Evidence changed before comparison")

            def valid():
                return (time() < manifest["expires"] and read(BASE / "state.json")["manifest"] == binding
                        and digest(read(BASE / "input.json")) == binding == digest(read(frozen))
                        and evidence(prompt, source) == prior["records"])

            then = perf_counter()
            response, cached = attempt(i, source, prompt, schema, stamp, binding, spent, valid)
            timing.update(providerMs=elapsed(then), cached=cached)
            receipt.update(response)
            check(spent + receipt["cost"] <= CEILING and valid())
            return checked(receipt, source, stamp)

        answers, row = simulate(stage, history, manifest, read_model, state["revision"], ticket,
                                comparative=revision)
        check(receipt)
        if timing["cached"]:
            row = read(file)
            check(len(row["swipeMs"]) == len(answers) and row["ordinal"] == i + 1)
        else:
            row.update(ordinal=i+1, providerMs=timing["providerMs"],
                       localMs=row["preparationMs"] - timing["providerMs"],
                       baselineReplayMs=prior["replayMs"], baselineCost=prior["cost"])
            write(file, row)
        state["decisions"].append(answers)
        state["costs"].append(receipt["cost"])
        state["revision"] = digest([state["revision"], ticket, answers])
        metrics["completed"].append(row)
        metrics["finished"] = i + 1 == len(verified)
        state["status"] = "complete" if metrics["finished"] else "available"
        write(OUT / "live-state.json", state, update=True)
        write(OUT / "metrics.json", metrics, update=True)
        print(encode(dict(stage=i+1, cards=len(answers), providerMs=round(row["providerMs"]),
                          preparationMs=round(row["preparationMs"]), cost=sum(state["costs"]),
                          replay=timing["cached"])), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--submit", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    data = baseline()
    print(encode(dict(verified=len(data[2]), ceiling=CEILING)), flush=True)
    if args.submit:
        run(*data)
