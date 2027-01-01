"""One immutable, conditional interview per approved connection.

Only a trusted import process can supply projections. The app sends choices,
never evidence, prompt text, prior claims, or arbitrary destinations.
"""
import json
import math
import os
import re
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from http.client import HTTPSConnection
from uuid import UUID
from time import time

import anchor_reader
import connected_deck as connected
import dynamic_review
import local_counter
import sol_anchors as core
from portfolio_review import check, digest, encode
from progressive_review import Background, PERSONALITY
from written_ontology import observation_rows


def validate(stage):
    src, cards = stage["id"], stage["cards"]
    check(cards and len(cards) == len({c["id"] for c in cards}))
    for c in cards:
        check(c["date"] is None and set(c) <= {
            "source","id","action","date","context","event","music","music_activity","mirror"})
        if src == "combined":
            check(c["source"] in core.prep.PERSONALITY_PROVIDERS)
        else:
            check(c["source"] not in core.prep.PERSONALITY_PROVIDERS and core._group(c["source"]) == src)
        if src not in connected._RESTRICTED:
            core._check_card(c)
    if src in connected._RESTRICTED:
        observation_rows.rows(cards)


def open_stage(stage, previous, owner, reader, valid, *, comparative=False):
    validate(stage)
    src, cards = stage["id"], stage["cards"]
    dest = PERSONALITY if src == "combined" else src
    bg = None
    if dest != "health":
        bg = Background(previous, owner=owner, destination=dest,
                        typed=getattr(comparative,"value",None) in ("pivotal-v1","hybrid-v1"),
                        personality=cards if dest == PERSONALITY else None,
                        authorize=lambda who, to, stamp: who == owner and to == dest and valid())
    if src == "combined":
        return bg.combined(cards, reader, one_call=True, comparative=comparative)
    return dynamic_review.open_review(cards, reader, owner=owner, background=bg,
        scoped=src in connected._RESTRICTED, local_guard=valid, comparative=comparative)


def advance(interview, choice):
    token, = interview.offers().values()
    return interview.answer(token, choice)


def finish(interview, answers):
    for choice in answers:
        interview = advance(interview, choice)
    state = interview._state
    check(not state.queue and not state.rejected)
    # A settled handoff contains only the selected path, with no playable plan.
    return core.Interview(replace(state, queue=[]), interview._reader)


class _PlanTrace:
    """Bind the interpretation behind each choice, including terminal effects.

    Visible nodes can be shared even when their evidence or effects differ.
    Record the semantic state before node sharing on every reachable path.
    Inventory-only claims are intentionally absent from the streamed plan.
    """
    def __init__(self, plan, state):
        self.ids = {c["i"] for c in plan["claims"]}
        self.definitions = {}
        self.hash = sha256()
        # Row and testimony indices are meaningful only inside this snapshot.
        self.add([plan, state.cards, state.earlier, state.history])

    def add(self, record):
        self.hash.update(encode(record).encode() + b"\n")

    def observe(self, state):
        active = []
        for claim in state.claims:
            if claim["id"] not in self.ids:
                continue
            # A conditional claim can be activated by different testimony.
            # Serialize each distinct definition just once across the tree.
            key = (claim["id"], tuple(claim["testimony"]))
            if key not in self.definitions:
                self.definitions[key] = deepcopy(claim)
                self.add(claim)
            else:
                check(claim == self.definitions[key], "Inconsistent planned claim")
            active.append(key)
        self.add([active, state.queue, state.history[state.inherited_answers:],
                  state.status, state.changes])


def compile_deck(interview, source, revision, ticket, *, trace=None):
    nodes, intern = [], {}
    def visit(cursor):
        state = cursor._state
        check(not state.rejected)
        if trace is not None:
            trace.observe(state)
        if not state.queue:
            return 0
        offer, = state.queue
        claim, = (c for c in state.claims if c["id"] == offer["target"])
        question = claim["question"]
        children = {ch:visit(advance(cursor, ch)) for ch in sorted(core.CHOICES)}
        key = (question, offer["kind"], offer["why"], tuple(children.items()))
        if key not in intern:
            n = intern[key] = len(nodes) + 1
            nodes.append(dict(id=n, question=question, kind=offer["kind"], why=offer["why"], next=children))
        return intern[key]
    root = visit(interview)
    return dict(version=1, source=source, revision=revision, ticket=ticket,
                limit=interview._state.limit, root=root, nodes=nodes)


# One unit is half a microdollar. Charge all input at the uncached rate.
UNITS = 2_000_000
CAP = 2 * UNITS
INPUT_RATE, OUTPUT_RATE = 5, 24
INPUT_MARGIN = 2048
MIN_OUTPUT = 8000
BREADTH_PREFIX = "written-breadth-1\n"
PIVOTAL_PREFIX = "written-pivotal-1\n"
HYBRID_PREFIX = "written-hybrid-1\n"
STREAM_PREFIXES = {"breadth-v1": BREADTH_PREFIX, "pivotal-v1": PIVOTAL_PREFIX,
                   "hybrid-v1": HYBRID_PREFIX}
# Protect a joint output floor plus an input allowance before the first
# connection. Earlier sources never read future evidence to set this aside.
JOINT_OUTPUT = 16_000
JOINT_RESERVE = JOINT_OUTPUT * OUTPUT_RATE + CAP // 6


def allocation(prompt, source):
    """Return protected future units and the current stage's output floor."""
    if not prompt.startswith(HYBRID_PREFIX):
        return 0, MIN_OUTPUT
    check(type(source) is str and source)
    return (0, JOINT_OUTPUT) if source == "combined" else (JOINT_RESERVE, MIN_OUTPUT)


def price(i, o):
    return (INPUT_RATE*i + OUTPUT_RATE*o) / UNITS


def count_input(packet):
    """Non-generating preflight. Use the same US project and exact text schema."""
    project = os.environ.get("WRITTEN_PROFILE_OPENAI_PROJECT", "")
    key = os.environ.get("WRITTEN_PROFILE_OPENAI_API_KEY", "")
    check(re.fullmatch(r"[A-Za-z0-9_-]+", project) and re.fullmatch(r"[!-~]+", key)
          and key != os.environ.get("OPENAI_ADMIN_KEY"))
    check(packet["model"] == core.SOL and packet["store"] is False)
    body = json.dumps({k: packet[k] for k in ("model", "input", "text", "reasoning")},
                      separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    conn = HTTPSConnection("us.api.openai.com", timeout=20)
    try:
        conn.request("POST", "/v1/responses/input_tokens", body=body,
                     headers={"Authorization": "Bearer " + key, "OpenAI-Project": project,
                              "Content-Type": "application/json"})
        with conn.getresponse() as response:
            check(response.status == 200 and
                  response.getheader("Content-Type", "").split(";")[0].strip().lower()=="application/json")
            data = response.read(4097)
            check(len(data) <= 4096)
            obj = anchor_reader._decode(data)
            check(obj["object"] == "response.input_tokens" and
                  type(obj["input_tokens"]) is int and obj["input_tokens"] > 0)
            return obj["input_tokens"]
    except Exception:
        raise anchor_reader.ReaderError("input-count-failed") from None
    finally:
        conn.close()


def reservation(prompt, schema, spent, limit, authorize, *, streaming, source=None):
    """Bound this response against the actual remaining session allowance."""
    check(type(spent) in (int, float) and 0 <= spent < CAP / UNITS)
    prior = math.ceil(spent * UNITS)
    protected, minimum = allocation(prompt, source)
    remaining = CAP - prior - protected
    check(remaining >= INPUT_MARGIN * INPUT_RATE + minimum * OUTPUT_RATE and authorize(),
          "Insufficient budget or access")
    body = anchor_reader._request(core.SOL, prompt, schema, (), limit, stream=streaming)
    # Retain the cheap byte bound whenever the entire response fits. Breadth
    # sessions never send the user packet twice, even under budget pressure.
    counted = (len(body) + INPUT_MARGIN)*INPUT_RATE + limit*OUTPUT_RATE > remaining
    inputs = len(body)
    method = "bytes"
    if counted:
        check(authorize())
        if prompt.startswith(tuple(STREAM_PREFIXES.values())):
            method = "o200k_base"
            tokens = local_counter.count(body)
            check(type(tokens) is int and 0 < tokens <= len(body))
            inputs = (tokens*105 + 99)//100
        else:
            method = "provider"
            inputs = count_input(anchor_reader._decode(body))
        check(type(inputs) is int and inputs > 0)
    bound = inputs + INPUT_MARGIN
    output = min(limit, (remaining - bound*INPUT_RATE)//OUTPUT_RATE)
    check(output >= minimum, "Insufficient budget")
    if output != limit:
        body = anchor_reader._request(core.SOL, prompt, schema, (), output, stream=streaming)
    return dict(input_bound=bound, output_cap=output, body_bytes=len(body),
                counted=counted, count_method=method, prior_units=prior,
                reserved_total=(prior + bound*INPUT_RATE + output*OUTPUT_RATE + protected)/UNITS,
                **(dict(joint_reserve=protected/UNITS) if prompt.startswith(HYBRID_PREFIX) else {}))


def plan_stream(stage,previous,owner,prompt,schema,revision,ticket,valid,install,*,policy=None,bind=None):
    """Check a complete graph before publishing any card on a streaming host."""
    import adaptive_plan
    from comparative_selection import Revision
    policy=Revision.ADAPTIVE if policy is None else policy
    check(policy in (Revision.ADAPTIVE,Revision.ADAPTIVE_EXAMPLES,Revision.DECK_FIRST,
                     Revision.CONSOLIDATED,Revision.BREADTH,Revision.PIVOTAL,Revision.HYBRID))
    def accept(plan):
        def replay(p,s):
            check(p==prompt and s==schema and valid())
            if policy in (Revision.CONSOLIDATED,Revision.BREADTH,Revision.PIVOTAL,Revision.HYBRID):
                return dict(plan=plan,inventory=dict(claims=[],links=[],groups=[]),annotations=[])
            if policy is Revision.DECK_FIRST:
                return dict(plan=plan,inventory=dict(claims=[],links=[]),annotations=[])
            return dict(plan=plan,annotations=[])
        current=open_stage(stage,previous,owner,replay,valid,comparative=policy)
        trace=_PlanTrace(plan,current._state) if bind is not None else None
        wire=compile_deck(current,stage["id"],revision,ticket,trace=trace)
        check(len(encode(wire).encode()) < 4_000_000 and valid())
        if trace is not None:
            bind(trace.hash.digest())
        install(wire)
    return adaptive_plan.PlanStream(schema,accept)


def infer(src, prompt, schema, spent, authorize, *, stream_piece=None):
    # Broad discovery can be substantially larger than the card graph. Keep
    # the historical cap for old manifests and the same spend guard for both.
    discovery = prompt.startswith(("written-discovery-1\n","written-adaptive-1\n","written-adaptive-3\n",
                                   "written-consolidated-1\n", BREADTH_PREFIX, PIVOTAL_PREFIX, HYBRID_PREFIX))
    limit = 32000 if discovery else (14000 if src == "combined" else 9000)
    hold = reservation(prompt, schema, spent, limit, authorize, streaming=stream_piece is not None, source=src)
    limit = hold["output_cap"]
    submitted = False
    def reserve(**req):
        nonlocal submitted
        if submitted or req != dict(model=core.SOL, image_count=0, body_bytes=hold["body_bytes"],
                                    max_output_tokens=limit) or not authorize():
            return False
        submitted = True
        return True
    result, usage = anchor_reader.call(prompt, schema, model=core.SOL, transport="api",
        reserve=reserve, max_output_tokens=limit, timeout=400,
        **({"stream_piece":stream_piece} if stream_piece is not None else {}))
    check(submitted and 0 <= usage["input_tokens"] <= hold["input_bound"]
          and 0 <= usage["output_tokens"] <= limit, "Usage outside reservation")
    return dict(result=result, usage=usage, cost=price(usage["input_tokens"], usage["output_tokens"]),
                reservation=hold)


def generate(manifest, decisions, revision, ticket, retrieve, store, authorize, submit=infer, *, install=None):
    """Reconstruct prior selected branches from exact, private model receipts.
    The current submission is the sole non-replay call. Never retry a debit.
    """
    owner, stages = manifest["owner"], manifest["stages"]
    # The policy belongs to the authorized import. Never switch a running
    # session to a different prompt or response schema on a deployment.
    policy = manifest.get("selection", "conditional-v1")
    comparative = False
    if policy != "conditional-v1":
        from comparative_selection import Revision
        comparative = Revision(policy)
    check(install is None or (comparative and comparative in
          (Revision.ADAPTIVE,Revision.ADAPTIVE_EXAMPLES,Revision.DECK_FIRST,
           Revision.CONSOLIDATED,Revision.BREADTH,Revision.PIVOTAL,Revision.HYBRID) and callable(install)))
    installed, bindings = [], []
    check(manifest["version"] == 1 and str(UUID(owner)) == owner)
    check(stages[-1]["id"] == "combined" and len({s["id"] for s in stages}) == len(stages))
    check(len(decisions) < len(stages) and authorize())
    previous, spent = [], 0
    def valid():
        return time() < manifest["expires"]
    for i in range(len(decisions)+1):
        stage = stages[i]
        src = stage["id"]
        current = i == len(decisions)
        receipt = {} if current else retrieve(i)
        if not current:
            if submit is infer:
                usage = receipt["usage"]
                check(all(type(usage[k]) is int and usage[k] >= 0 for k in ("input_tokens", "output_tokens"))
                      and receipt["cost"] == price(usage["input_tokens"], usage["output_tokens"])
                      and receipt["source"] == src and receipt["checksum"] == digest(receipt["result"]))
            spent += receipt["cost"]
            # Fitness never enters another source's evidence or testimony.
            if src == "health" or stages[len(decisions)]["id"] == "health":
                continue

        def read(prompt, schema):
            stamp = digest([core.SOL, prompt, schema])
            if current:
                check(not receipt and valid() and authorize())
                # A changed prompt version must never silently switch a
                # breadth session back to an external count preflight.
                if policy in STREAM_PREFIXES:
                    check(prompt.startswith(STREAM_PREFIXES[policy]))
                if install is None:
                    response = submit(src, prompt, schema, spent, authorize)
                else:
                    def publish(wire):
                        check(not installed and len(bindings)==1 and valid() and authorize())
                        installed.append(digest(wire))
                        install(wire)
                    # No IO in the local walk. Recheck the live session at
                    # publication, receipt storage and final conditional write.
                    stream=plan_stream(stage,previous,owner,prompt,schema,revision,ticket,
                                       valid,publish,policy=comparative,bind=bindings.append)
                    response=submit(src,prompt,schema,spent,authorize,stream_piece=stream.feed)
                    stream.finish(response["result"])
                receipt.update(response, stamp=stamp, source=src, checksum=digest(response["result"]))
                store(i, receipt)
            check(receipt["source"] == src and receipt["stamp"] == stamp
                  and receipt["checksum"] == digest(receipt["result"]))
            return receipt["result"]

        interview = open_stage(stage, previous, owner, read, valid, comparative=comparative)
        if current:
            trace = (_PlanTrace(receipt["result"]["plan"], interview._state)
                     if install is not None else None)
            deck = compile_deck(interview, src, revision, ticket, trace=trace)
            check(install is None or installed==[digest(deck)])
            if trace is not None:
                check(bindings==[trace.hash.digest()], "Streamed interpretation changed")
            check(len(encode(deck).encode()) < 4_000_000 and valid() and authorize())
            return deck, receipt["cost"]
        previous.append(finish(interview, decisions[i]))
