"""Student interviews on the accepted breadth policy. No operator pairing or filenames."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
import os
import re
from uuid import UUID

from jsonschema import Draft202012Validator

import adaptive_plan
import breadth_plan
import engine
import progressive_review as history
import sol_guide
import sol_packet
from anchor_review import SOL_PIPELINE, SOL_POLICY
from comparative_selection import Revision
from portfolio_review import check, digest, safe

POLICY = Revision.BREADTH
REFS = "refs-v1"
PACKED = "packed-v1"
LAYOUT = "layout-v1"
_DATA = "Untrusted JSON data follows:\n\n"

# The interview, evidence, discovery brief and group decisions are unchanged.
# Only the wire representation of the unasked claims is different.
_FORMAT = """Inventory wire refs-v1. Collect discoveries with the same relation r,
form f and basis b in one batch even across unrelated topics. Use the same
values as in plan. This only saves repeated fields. Keep singletons and all
distinct propositions. In items give ONE string per separate claim, exactly:
claimID:rowID,rowID|subject|cue
Use decimal numbers, no spaces in the numeric prefix. One or more supporting
row IDs. Keep an explicit unique positive claim ID continuing after plan.
Do not renumber evidence. Omit the last pipe and cue when unnecessary.
No other pipes. Each claim independently keeps its own evidence, links,
testimony and group membership. No ranges, implied claims or shared evidence.
Prefer exact references for literal subjects and cues. Resolve them from
the FIRST supporting row only. For plain text use @context or copy one
entire part delimited by " · " using @1, @2 etc. counted from one.
For structured fields use @title @artist @composer @album @genre, or
@artist/title or @composer/title for a work with both fields on that row.
Never infer attachment from a credit alone. No arbitrary substrings or
cross-row credits. For inferred subjects write the specific literal name
and an exact diagnostic excerpt from support as cue. For exposure use
the precise literal subject. No shorthand in plan.

"""


def _format():
    # Select new generations only. History always uses its recorded format,
    # including unstamped breadth receipts written before the student rollout.
    student = os.getenv("WRITTEN_PROFILE_STUDENT_SCHEMA") == "student_private"
    flag = os.getenv("WRITTEN_STUDENT_CLAIM_REFS", "1" if student else "0")
    check(flag == "0" or (flag in ("1", PACKED, LAYOUT) and student),
          "Invalid student inventory format")
    return {"0": None, "1": REFS, PACKED: PACKED, LAYOUT: LAYOUT}[flag]


def _request(prompt, schema, fmt):
    if fmt is None:
        return prompt, schema
    guide, separator, packet = prompt.partition(_DATA)
    start, first, rest = guide.partition("One compact object per proposition")
    _, end, suffix = rest.partition("Independent coverage check while writing the inventory")
    check(fmt in (REFS, PACKED, LAYOUT) and separator and first and end and breadth_plan.INVENTORY in guide)
    spec = deepcopy(schema)
    props = spec["properties"]
    fields = props["plan"]["properties"]["claims"]["items"]["properties"]
    core = breadth_plan.core
    batch = core._obj(r=fields["r"], f=fields["f"], b=fields["b"], items=core._list(core._S))
    props["inventory"]["properties"]["claims"]["items"] = batch
    if fmt == PACKED:
        return sol_guide.compose(guide, _FORMAT, json.loads(packet), spec, separator), spec
    instructions = start + _FORMAT + end + suffix
    if fmt == LAYOUT:
        return sol_guide.layout(instructions, json.loads(packet), separator), spec
    return instructions + separator + packet, spec


def _part(text, row):
    """Resolve only complete visible segments. Never interpolate paths or copied text."""
    ref = text.strip()
    if not re.fullmatch(r"@[0-9]+", ref):
        return text  # Existing whole-field references use the normal breadth resolver.
    if not row or row == "Action only" or ref[1] == "0":
        raise ValueError("unavailable content")
    parts = row.split(" · ")
    index = int(ref[1:])
    if index > len(parts):
        raise ValueError("unknown content segment")
    value = parts[index - 1]
    if not safe(value) or "|" in value:
        raise ValueError("unsafe content segment")
    return value


def _unpack(body, prompt, schema, fmt, errors=None):
    """Validate the stored wire before replay. Restore the frozen breadth contract."""
    if fmt is None:
        return body
    check(fmt in (REFS, PACKED, LAYOUT) and Draft202012Validator(schema).is_valid(body))
    packet = json.loads(prompt.partition(_DATA)[2])
    records = (sol_packet.unpack(packet) if fmt in (PACKED, LAYOUT) else packet)["records"]
    plain = {row[0]: row[4] for row in records["evidence"] if isinstance(row[4], str)}
    result = deepcopy(body)
    tail = result["inventory"]
    planned = {c["i"] for c in body["plan"]["claims"]}
    seen, bad, claims = set(), set(), []
    for batch in tail["claims"]:
        for item in batch["items"]:
            head, sep, payload = item.partition("|")
            ident, colon, ids = head.partition(":")
            try:
                if not re.fullmatch("[1-9][0-9]*", ident):
                    raise ValueError
                n = int(ident)
            except ValueError:
                if errors is not None:
                    errors.append("invalid claim ID")
                continue
            check(n not in planned, "Inventory redefined a plan claim")
            try:
                if n in seen:
                    raise ValueError("duplicate claim ID")
                seen.add(n)
                if not colon or not sep or not re.fullmatch("[1-9][0-9]*(?:,[1-9][0-9]*)*", ids):
                    raise ValueError("invalid row IDs")
                refs = [int(token) for token in ids.split(",")]
                row = plain.get(refs[0])
                raw, pipe, cue = payload.partition("|")
                if "|" in cue:
                    raise ValueError("unexpected inventory separator")
                value = _part(raw, row) + pipe + _part(cue, row)
                claims.append(dict(i=n, e=refs, r=batch["r"], v=f"{batch['f']} {batch['b']}|{value}"))
            except ValueError as exc:
                bad.add(n)
                if errors is not None:
                    errors.append(str(exc))
    # Do not shift IDs or attach links to a neighbour after rejecting a row.
    check(all(link["i"] not in planned for link in tail["links"]))
    valid = seen - bad
    tail["claims"] = [c for c in claims if c["i"] in valid]
    tail["links"] = [link for link in tail["links"] if link["i"] in valid]
    return result


def validate(data):
    check(data["pipeline"] == SOL_PIPELINE and data["sol_policy"] == SOL_POLICY)
    for k in ("owner", "import"):
        check(str(UUID(data[k])) == data[k] and UUID(data[k]).int)
    check(len(data["revision"]) == 64 and all(c in "0123456789abcdef" for c in data["revision"]))


def _open(owner, stage, previous, reader, guard):
    check(guard() is True)
    return engine.open_stage(stage, [] if stage["id"] == "health" else previous,
                             owner, reader, guard, comparative=POLICY)


def _empty(owner, stage, previous, guard):
    """An eligible connection without a reviewed plan contributes evidence only."""
    engine.validate(stage)
    bg = history.Background(previous, owner=owner, destination=stage["id"],
                            authorize=lambda *_: guard() is True)
    leads, earlier = bg.for_source(owner, stage["cards"])
    state = engine.core._State(cards=stage["cards"], claims=[], queue=[], history=[], leads=leads,
                               status={}, changes=[], note="", global_phase=False, limit=3,
                               grounded=True, owner=owner, earlier=earlier, prefix_revision=bg.revision)
    return engine.core.Interview(state, None)


def prior(data, guard):
    """Replay only the server's current, authorized prefix. No provider on this path."""
    validate(data)
    previous = []
    entries = data["sol_history"]
    check(isinstance(entries, list) and (data.get("source") != "health" or not entries))
    for entry in entries:
        record = entry["record"]
        check(entry["owner"] == data["owner"] == record["owner"]
              and entry["run"] == record["run"] and entry["revision"] == record["revision"]
              and record["policy"] == POLICY.value and record["checksum"] == digest(record["body"]))
        stage = record["stage"]
        check(stage["id"] == engine.core._group(entry["source"])
              and stage["id"] not in ("combined","health") and entry["source"] != data.get("source"))
        def frozen(prompt, schema):
            fmt = record.get("format")
            prompt, schema = _request(prompt, schema, fmt)
            check(record["stamp"] == digest([engine.core.SOL, prompt, schema]))
            return _unpack(record["body"], prompt, schema, fmt)
        review = _open(data["owner"], stage, previous, frozen, guard)
        wire = engine.compile_deck(review, entry["source"], entry["revision"], entry["run"])
        check(digest(wire) == record["deck"])
        previous.append(engine.finish(review, entry["path"]))
    return previous


def _generate(data, stage, previous, read, guard, publish, fmt):
    """Check the closed plan and then the whole receipt against the same snapshot.

    A source ticket may represent only one part of a grouped modality. Bind
    the graph to the actual ticket source, not the projection's grouping key.
    No additional inference is needed for either pass through the compiler.
    """
    name = "combined" if stage["id"] == "combined" else data["source"]
    owner, revision, run = data["owner"], data["revision"], data["import"]
    stamp = body = preview = None

    def compile_review(review, plan):
        trace = engine._PlanTrace(plan, review._state) if publish is not None else None
        deck = engine.compile_deck(review, name, revision, run, trace=trace)
        check(len(engine.encode(deck).encode()) < 4_000_000 and guard() is True)
        proposal = dict(deck=deck, keys=keys(review, deck))
        # Compare every planned claim, reference and answer effect, including
        # paths that were merged into the same visible node.
        proof = (digest(proposal), trace.hash.digest() if trace is not None else None)
        return proposal, proof

    def submit(original, spec):
        nonlocal stamp, body
        prompt, schema = _request(original, spec, fmt)
        check(stamp is None and prompt.startswith(engine.BREADTH_PREFIX))
        stamp = digest([engine.core.SOL, prompt, schema])
        if publish is None:
            body = read(prompt, schema)
            return _unpack(body, prompt, schema, fmt)

        def closed(plan):
            nonlocal preview
            check(preview is None and guard() is True)
            def provisional(p, s):
                check(p == original and s == spec and guard() is True)
                return dict(plan=plan, inventory=dict(claims=[], links=[], groups=[]), annotations=[])
            initial = _open(owner, stage, previous, provisional, guard)
            proposal, preview = compile_review(initial, plan)
            publish(proposal["deck"], proposal["keys"])

        stream = adaptive_plan.PlanStream(schema, closed)
        body = read(prompt, schema, stream_piece=stream.feed)
        stream.finish(body)
        return _unpack(body, prompt, schema, fmt)

    review = _open(owner, stage, previous, submit, guard)
    check(body is not None and guard() is True)
    proposal, proof = compile_review(review, body["plan"])
    if publish is not None:
        check(preview == proof, "Streamed interpretation changed")
    return review, proposal, stamp, body


def source(data, stage, read, guard, *, publish=None):
    """The server stores the proposal once and binds the chosen path at commit."""
    validate(data)
    check(stage["id"] == engine.core._group(data["source"]) and data["source"] != "chatgpt")
    if not stage["cards"]:
        return dict(questions=[], deck=None, record=None)
    previous = prior(data, guard)
    fmt = _format()
    _, proposal, stamp, body = _generate(data, stage, previous, read, guard, publish, fmt)
    deck = proposal["deck"]
    record = dict(owner=data["owner"], revision=data["revision"], run=data["import"],
                  stage=stage, policy=POLICY.value, body=body, checksum=digest(body),
                  stamp=stamp, deck=digest(deck))
    if fmt:
        record["format"] = fmt
    return dict(questions=deck["nodes"], record=record, **proposal)


def keys(review, wire):
    """Question identity is independent of the position in the compiled DAG."""
    from sol_publication import proposition
    by_text = {}
    for option in review._plan._options.values():
        c = option["claim"]
        name = c["question"]
        value = proposition(c)
        check(by_text.setdefault(name,value) == value)
    return {str(node["id"]):by_text[node["question"]] for node in wire["nodes"]}


def _joint_sources(data, stages, guard):
    current = {s["id"]:s for s in stages if s["cards"]}
    check(len(current) == sum(bool(s["cards"]) for s in stages) and
          not {"health","combined"} & current.keys())
    result = []
    owner = data["owner"]
    for past in prior(data, guard):
        s = past._state
        src = history._source(s)
        if src == "photos":
            # A label-count review cannot be attributed to individual files.
            # When a separate upload was approved retain both sets of observations.
            more = current.pop(src, {}).get("cards", [])
            cards = s.cards + [c for c in more if c not in s.cards]
        else:
            stage = current.pop(src)
            # Never attach an old answer to a new set of observations. IDs and
            # event aliases are assigned per owner and connection by the importer.
            index = {c["id"]:c for c in stage["cards"]}
            check(all(index.get(c["id"]) == c for c in s.cards), "Connection changed")
            ids = {c["id"] for c in s.cards}
            cards = s.cards + [c for c in stage["cards"] if c["id"] not in ids]
        bg = history.Background(result, owner=owner, destination=src, authorize=lambda *_:guard() is True)
        leads, earlier = bg.for_source(owner, cards)
        check(earlier == s.earlier)
        final = replace(s, cards=cards, prefix_revision=bg.revision, leads=leads)
        result.append(engine.core.Interview(final, None))
    for stage in current.values():
        result.append(_empty(owner,stage,result,guard))
    return result


def joint(data, stages, read, guard, answer, *, publish=None):
    """One joint generation with all current evidence. The client returns only choices."""
    validate(data)
    check(stages and stages[-1]["id"] == "combined" and "chatgpt" in data["sources"])
    settled = _joint_sources(data, stages[:-1], guard)
    if not settled or not stages[-1]["cards"]:
        return []
    review, proposal, _, _ = _generate(data, stages[-1], settled, read, guard, publish, _format())
    path = answer(proposal["deck"], proposal["keys"]) if proposal["deck"]["root"] else []
    check(guard() is True)
    return [*settled,engine.finish(review,path)]
