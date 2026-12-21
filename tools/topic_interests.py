"""Verify archived interest decisions against their signed inventory."""
from __future__ import annotations
from pathlib import Path
import concise_profile as cp
import concise_questions as cq
import concept_replay as cr
import run_sol_analysis as sol
from written_ontology.question_concepts import concept_key
from written_ontology.sol_pipeline import MODEL
from written_ontology.sol_questions import _norm

VERSION = "topic-review-v1"


def project(rows, decisions):
    """Only positive references can enter the private draft or pending review."""
    result = []
    for d in decisions:
        if d["status"] not in ("ask","inferred"):
            continue
        refs = d["refs"]
        if not refs or not set(refs) <= set(d["members"]):
            raise ValueError("Unbound topic")
        evidence = [sol._resolve(rows, n) for n in refs]
        ids = list(dict.fromkeys(k for c in evidence for k in c["ids"]))
        sources = sorted({s for c in evidence for s in c["sources"]})
        pending = d["status"] == "ask"
        result.append(dict(
            id="C"+cp.digest(["topic", _norm(d["subject"])])[:24],
            subject=d["subject"], label=d["subject"], kind="interest", category="topic",
            primary=refs[:1], detail=refs[1:], ids=ids, reason=d["reason"], alternative=d["rival"],
            sources=sources, source_count=len({cr.recall.family(s) for s in sources}),
            confidence="tentative" if pending else "supported", needs_verification=False,
            topic_status=d["status"], topic_id=d["id"], usefulness=d["why"],
            score=evidence[0]["score"], anchor_rank=evidence[0]["rank"]))
    if len({c["id"] for c in result}) != len(result):
        raise ValueError("Duplicate topic identity")
    result.sort(key=lambda c: (c["anchor_rank"], c["id"]))
    return [dict(c, rank=n) for n,c in enumerate(result,1)]


def choices(profile):
    return {c["rank"]:dict(id=c["rank"], after_genre=0, follow_up=False, why=c["usefulness"])
            for c in profile if c.get("topic_status") == "ask"}


def validate_deck(profile, questions):
    pending = {c["id"]: c for c in profile if c.get("topic_status") == "ask"}
    keys = set()
    for q in questions:
        key = concept_key(q["question"])
        if key in keys:
            raise ValueError("Repeated question concept")
        keys.add(key)
        if q["category"] != "topic":
            continue
        if len(q["claim_ids"]) != 1:
            raise ValueError("Unbound topic decision")
        c = pending.pop(q["claim_ids"][0], None)
        if (not c or c["ids"] != q["evidence_ids"] or
                cq.wording(c)[0] != q["question"]):
            raise ValueError("Unbound topic card or citation")
    if pending:
        raise ValueError("Lost selected topic")


def design_for(rows, fingerprint):
    return dict(version=VERSION, model=MODEL, input=fingerprint, ranked=len(rows),
                claims=cp.digest(rows), code={f.name: cr.recall.sha(f) for f in
                    map(Path, (__file__, cp.__file__, cq.__file__, cr.__file__, sol.__file__))})


def locked(path, dest):
    rows, fingerprint = cp.frozen(path)
    lock = cr.recall.load(dest/"freeze.json")
    if (any(lock.get(k) != v for k,v in design_for(rows, fingerprint).items())
            or lock["output"] != cr.recall.sha(dest/"new.json")
            or any(cr.recall.sha(dest/name) != digest for name, digest in lock["artifacts"].items())):
        raise ValueError("Changed topic review or claim input")
    data = cr.recall.load(dest/"new.json")
    if project(rows, cr.recall.load(dest/"decisions.json")) != data["claims"]:
        raise ValueError("Topic projections changed")
    validate_deck(data["claims"], data["questions"])
    return data
