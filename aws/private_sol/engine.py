"""One immutable, conditional interview per approved connection.

Only a trusted import process can supply projections. The app sends choices,
never evidence, prompt text, prior claims, or arbitrary destinations.
"""
import json
from dataclasses import replace
from uuid import UUID
from time import time

import anchor_reader
import connected_deck as connected
import dynamic_review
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


def compile_deck(interview, source, revision, ticket):
    nodes, intern = [], {}
    def visit(cursor):
        state = cursor._state
        check(not state.rejected)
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


def price(i, o):
    return (2.5*i + 12*o) / 1_000_000


def plan_stream(stage,previous,owner,prompt,schema,revision,ticket,valid,install,*,policy=None):
    """Check a complete graph before publishing any card on a streaming host."""
    import adaptive_plan
    from comparative_selection import Revision
    policy=Revision.ADAPTIVE if policy is None else policy
    check(policy in (Revision.ADAPTIVE,Revision.ADAPTIVE_EXAMPLES,Revision.DECK_FIRST,
                     Revision.CONSOLIDATED,Revision.BREADTH))
    def accept(plan):
        def replay(p,s):
            check(p==prompt and s==schema and valid())
            if policy in (Revision.CONSOLIDATED,Revision.BREADTH):
                return dict(plan=plan,inventory=dict(claims=[],links=[],groups=[]),annotations=[])
            if policy is Revision.DECK_FIRST:
                return dict(plan=plan,inventory=dict(claims=[],links=[]),annotations=[])
            return dict(plan=plan,annotations=[])
        current=open_stage(stage,previous,owner,replay,valid,comparative=policy)
        wire=compile_deck(current,stage["id"],revision,ticket)
        check(len(encode(wire).encode()) < 4_000_000 and valid())
        install(wire)
    return adaptive_plan.PlanStream(schema,accept)


def infer(src, prompt, schema, spent, authorize, *, stream_piece=None):
    # Broad discovery can be substantially larger than the card graph. Keep
    # the historical cap for old manifests and the same spend guard for both.
    discovery = prompt.startswith(("written-discovery-1\n","written-adaptive-1\n","written-adaptive-3\n",
                                   "written-consolidated-1\n","written-breadth-1\n"))
    limit = 32000 if discovery else (14000 if src == "combined" else 9000)
    def reserve(**req):
        return (req["model"] == core.SOL and req["image_count"] == 0
                and spent + price(req["body_bytes"]+2048,req["max_output_tokens"]) <= 2
                and authorize())
    result, usage = anchor_reader.call(prompt, schema, model=core.SOL, transport="api",
        reserve=reserve, max_output_tokens=limit, timeout=360,
        **({"stream_piece":stream_piece} if stream_piece is not None else {}))
    return dict(result=result, usage=usage, cost=price(usage["input_tokens"], usage["output_tokens"]))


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
           Revision.CONSOLIDATED,Revision.BREADTH) and callable(install)))
    installed=[]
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
            spent += receipt["cost"]
            # Fitness never enters another source's evidence or testimony.
            if src == "health" or stages[len(decisions)]["id"] == "health":
                continue

        def read(prompt, schema):
            stamp = digest([core.SOL, prompt, schema])
            if current:
                check(not receipt and valid() and authorize())
                if install is None:
                    response = submit(src, prompt, schema, spent, authorize)
                else:
                    def publish(wire):
                        check(not installed and valid() and authorize())
                        installed.append(digest(wire))
                        install(wire)
                    stream=plan_stream(stage,previous,owner,prompt,schema,revision,ticket,
                                       lambda:valid() and authorize(),publish,policy=comparative)
                    response=submit(src,prompt,schema,spent,authorize,stream_piece=stream.feed)
                    stream.finish(response["result"])
                receipt.update(response, stamp=stamp, source=src, checksum=digest(response["result"]))
                store(i, receipt)
            check(receipt["source"] == src and receipt["stamp"] == stamp
                  and receipt["checksum"] == digest(receipt["result"]))
            return receipt["result"]

        interview = open_stage(stage, previous, owner, read, valid, comparative=comparative)
        if current:
            deck = compile_deck(interview, src, revision, ticket)
            check(install is None or installed==[digest(deck)])
            check(len(encode(deck).encode()) < 4_000_000 and valid() and authorize())
            return deck, receipt["cost"]
        previous.append(finish(interview, decisions[i]))
