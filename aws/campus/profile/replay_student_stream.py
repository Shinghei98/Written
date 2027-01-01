"""Replay the private breadth benchmark on the student stream without provider access.

Run with the research Python environment and the existing local breadth directory:
    python -B aws/campus/profile/replay_student_stream.py
    python -B aws/campus/profile/replay_student_stream.py --markdown

Only aggregate statistics leave the process. The recorded first-plan and full
response clocks come from the same requests. No network, device or UI timing is
simulated, and summing local readiness times does not predict total onboarding.
"""
from argparse import ArgumentParser
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from statistics import median
import sys
from unittest.mock import patch
from uuid import UUID, uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "private_sol"))
import breadth_run as baseline
from breadth_run import anchor_reader, check, digest, encode, engine
from consolidation_audit import verify_paths
import sol_runtime
import sol_student
import sol_publication


class FrozenResponse:
    """Use the real stream reader. Withhold all inventory bytes until the deck is visible."""

    def __init__(self, receipt, wire, keys, votes):
        self.receipt, self.wire, self.keys, self.votes = receipt, wire, keys, votes
        self.lease = uuid4()
        self.reserved = self.sent = self.published = self.finished = self.settled = False

    def guard(self, action="current", cost=None):
        if action == "phase":
            check(self.wire["source"] == "combined" and cost in (2, 3, 4))
            return True
        if action != "current":
            check(action == "sol_cost:1" and self.finished and not self.settled)
            check(cost == sol_runtime._cost_microdollars(engine.core.SOL, self.receipt["usage"]))
            self.settled = True
        return True

    def directory(self, ticket):
        check(ticket == self.lease)
        return None

    def sol_reserve(self, ticket, units):
        check(ticket == self.lease and not self.reserved and 0 < units <= engine.CAP)
        self.reserved = True
        return True

    def sol_preview(self, ticket, proposal):
        check(ticket == self.lease and self.sent and not self.published and not self.finished)
        check(proposal == dict(deck=self.wire, keys=self.keys))
        self.published = True
        return True

    def sol_joint(self, ticket, proposal):
        check(self.wire["source"] == "combined" and ticket == self.lease)
        if proposal is not None:
            self.sol_preview(ticket, proposal)
            return {"state": "waiting"}
        check(self.published and self.finished and self.settled)
        return dict(state="complete", path=self.votes)

    def submit(self, body, timeout, key, project, *, stream):
        check(self.reserved and not self.sent and stream is not None)
        self.sent = True
        request = json.loads(body)
        prompt = request["input"][0]["content"][0]["text"]
        schema = request["text"]["format"]["schema"]
        check(request["stream"] is True and request["store"] is False)
        check(request["model"] == engine.core.SOL)
        check(self.receipt["stamp"] == digest([request["model"], prompt, schema]))
        result = self.receipt["result"]
        # Archived files are key-sorted. Restore the contract's plan-first order.
        check(next(iter(schema["properties"])) == "plan")
        plan = '{"plan":' + encode(result["plan"])
        tail = "," + encode({k: v for k, v in result.items() if k != "plan"})[1:]
        usage = self.receipt["usage"]
        message = dict(type="message", id="message", status="completed", role="assistant",
                       content=[dict(type="output_text", text=plan + tail)])
        completed = dict(id="response", model=request["model"], store=False, status="completed",
                         output=[message], usage=dict(
                             input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
                             input_tokens_details=dict(cached_tokens=usage["cached_input_tokens"]),
                             output_tokens_details=dict(reasoning_tokens=usage["reasoning_tokens"])))

        def lines():
            for part in (plan, tail):
                for i in range(0, len(part), 79):
                    event = dict(type="response.output_text.delta", item_id=message["id"],
                                 output_index=0, content_index=0, delta=part[i:i+79])
                    yield b"data: " + encode(event).encode() + b"\n"
                    yield b"\n"
                if self.wire["root"] or self.wire["source"] != "combined":
                    check(self.published, "No closed deck before the inventory")
            self.finished = True
            yield b"data: " + encode(dict(type="response.completed", response=completed)).encode() + b"\n"
            yield b"\n"

        events = lines()

        class Frames:
            @staticmethod
            def readline(limit):
                line = next(events, b"")
                check(len(line) <= limit)
                return line

        return stream.read(Frames())


def compare_paths(stage, initial, response, wire, previous):
    """Compare all reachable planned states, including changes on terminal edges."""
    def trace(review):
        effects = engine._PlanTrace(response["plan"], review._state)
        check(engine.compile_deck(review, wire["source"], wire["revision"], wire["ticket"],
                                  trace=effects) == wire)
        return effects.hash.digest()

    def prefix(prompt, schema):
        return dict(baseline.EMPTY, plan=response["plan"])

    early = engine.open_stage(stage, previous, initial._state.owner, prefix, lambda: True,
                              comparative=baseline.POLICY)
    check(trace(early) == trace(initial), "Changed branch effects")
    counts = verify_paths(initial)
    check(counts == verify_paths(early))
    return counts


def _compare():
    manifest = baseline.read(baseline.DEST / "input.json")
    metrics = baseline.read(baseline.DEST / "metrics.json")
    check(metrics["manifest"] == digest(manifest) and metrics["finished"])
    with redirect_stdout(StringIO()):
        reference = baseline.run(manifest, "replay")
    history, results, accepted = [], [], []
    stages = [stage for stage, *_ in reference if stage["id"] != "health"]
    owner = manifest["owner"]
    memories = 0
    for item, clocks in zip(reference, metrics["completed"], strict=True):
        stage, receipt, initial, settled, archived = item
        source = stage["id"]
        check(all(receipt[k] == clocks[k] for k in ("source", "seconds", "ready_seconds", "usage")))
        # Research tickets use full digests. The student contract requires a UUID.
        wire = dict(archived, ticket=str(UUID(archived["ticket"][:32])))
        votes = clocks["votes"]
        counts = compare_paths(stage, initial, receipt["result"], wire,
                               [] if source == "health" else accepted)
        store = FrozenResponse(receipt, wire, sol_student.keys(initial, wire), votes)
        data = dict(owner=owner, pipeline=sol_student.SOL_PIPELINE, sol_policy=sol_student.SOL_POLICY,
                    revision=wire["revision"], sol_history=[] if source == "health" else history,
                    sol_spent=0, sources=[source])
        data["import"] = wire["ticket"]
        if source == "combined":
            provider, = {row["source"] for row in stage["cards"]}
            sources = {event["source"] for s in stages[:-1] for card in s["cards"]
                       for event in ([card, card["mirror"]] if "mirror" in card else [card])}
            data["sources"] = sorted(sources | {"chatgpt"})
        else:
            data.update(kind="source", source=source)
        session = sol_runtime.Session(store, store.lease, data, store.guard, active=lambda: True)
        with patch.object(anchor_reader, "_submit", store.submit):
            if source == "combined":
                # These are already screened stages. Neither a photo archive
                # nor a second image pass is needed to replay this boundary.
                metadata = dict(provider=provider, detail_sha256=digest(stage["cards"]))
                expected = sol_publication.publish(data, metadata, [*accepted, settled])
                with patch.object(sol_runtime.sol_evidence, "full_stages", return_value=(stages, metadata)):
                    published = session.generate()
                check(published == dict(expected, sol_units=session.units))
                memories = len(published["claims"])
            else:
                with patch.object(sol_runtime.sol_evidence, "source_stage", return_value=stage):
                    out = session.generate()
                check(out["deck"] == wire and out["keys"] == store.keys)
                record = out["record"]
                check(record["body"] == receipt["result"] and record["checksum"] == receipt["checksum"])
                check(record["stage"] == stage and record["stamp"] == receipt["stamp"])
                if source != "health":
                    history.append(dict(owner=owner, source=source, run=data["import"],
                                        revision=data["revision"], record=record, path=votes))
                    accepted.append(settled)
        check(store.published == (source != "combined" or wire["root"] != 0))
        check(store.settled and session.usage["calls"] == 1)
        check(len(settled._state.claims) == clocks["claims"])
        results.append(dict(source=source, name=stage["name"], nodes=len(wire["nodes"]), claims=clocks["claims"],
                            paths=counts.get("paths", 0), transitions=counts.get("transitions", 0),
                            full=receipt["seconds"], early=receipt["ready_seconds"],
                            tail=receipt["seconds"] - receipt["ready_seconds"]))
    nonempty = [r for r in results[:-1] if r["nodes"]]
    return dict(stages=results, matching_memories=memories, policy=metrics["policy"],
                totals={k: sum(row[k] for row in results)
                        for k in ("claims", "paths", "transitions", "nodes", "full", "early", "tail")},
                playable_source_medians={k: median(r[k] for r in nonempty) for k in ("full", "early")})


def replay():
    with patch.dict(os.environ, dict(WRITTEN_PROFILE_OPENAI_PROJECT="offline",
                                    WRITTEN_PROFILE_OPENAI_API_KEY="offline",
                                    WRITTEN_PROFILE_STUDENT_SCHEMA="student_private"), clear=True), \
            patch("socket.socket.connect", side_effect=AssertionError("Offline only")):
        return _compare()


def markdown(report):
    """Only source display names, counts and recorded timings enter this report."""
    rows = report["stages"]
    nonempty = sum(bool(r["nodes"]) for r in rows[:-1])
    med = report["playable_source_medians"]
    total = report["totals"]
    print("# Student streaming · Data 1 replay\n")
    print(f"The median wait across the {nonempty} sources with questions fell from "
          f"**{med['full']:.1f} to {med['early']:.1f} seconds** "
          f"({1 - med['early'] / med['full']:.1%} earlier). This compares two delivery policies "
          "using the same recorded Sol responses. No new model requests were made.\n")
    print("## Time from model submission\n")
    print("Full response uses the recorded end of generation. Early result uses the time the "
          "whole validated question graph or an explicit empty plan became available. "
          "Background time includes the remaining claim inventory. It still has to finish. "
          "These clocks exclude uploads, queueing, device polling and any user response time.\n")
    print("| Connection | Full response | Early result | Background time | Question nodes | Terminal paths | Claims |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        print(f"| {r['name']} | {r['full']:.1f} s | {r['early']:.1f} s | {r['tail']:.1f} s | "
              f"{r['nodes']} | {r['paths']} | {r['claims']} |")
    print("\nNodes include alternative branches. Zero nodes means the model chose no question. "
          "A person follows one path through a playable deck. Claims are retained internal findings "
          "on the saved simulated answer path.\n")
    print("## What changes when another source connects\n")
    print(f"Across all sources and Personality, {total['tail']:.1f} seconds of generation occurred "
          "after the first complete graphs. This is the sum of time available for overlap. "
          f"The same requests still consumed {total['full']:.1f} seconds of model time. "
          "The next upload can proceed independently. Inference that relies on earlier answers must "
          "wait until both the answers and the full verified inventory are available. "
          "The actual end-to-end saving depends on when people connect and answer. This replay "
          "does not assume a swipe speed or measure a physical device.\n")
    print("## Checks on the saved responses\n")
    print(f"- All {len(rows)} model, prompt and response-schema fingerprints matched the "
          f"recorded `{report['policy']}` benchmark. The student worker ran with networking disabled "
          "and the original screened evidence. Stored responses were fed in chunks, holding the "
          "inventory back until the worker published the complete plan.")
    print(f"- All {total['nodes']} question nodes, {total['paths']} terminal paths and "
          f"{total['transitions']} transitions matched, including the effect of each answer "
          "on planned claims. The checks cover Yes, No, Skip and Favourite.")
    print(f"- The benchmark retained {total['claims']:,} claims. After replaying its original "
          "simulated answers, the final student publication matched the full-response reference "
          f"across all {report['matching_memories']:,} Memory entries and their evidence. "
          "Health stayed separate from Personality.")
    print("- This measures fidelity on fixed responses. It does not estimate agreement between "
          "independent Sol generations, truth of inferred claims or perceived question quality.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args()
    report = replay()
    if args.markdown:
        markdown(report)
    else:
        print(json.dumps(report, indent=2))
