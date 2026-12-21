"""Read and verify sealed topic decks for offline analysis."""
from pathlib import Path
import concise_profile as cp
import concise_questions as cq
import concept_replay as cr
import conditional_questions as delivery
import run_sol_analysis as sol
import topic_interests as base
import topic_metadata as tm
from written_ontology.sol_contract import validate_claims
from written_ontology.sol_pipeline import MODEL
from written_ontology.sol_questions import _norm

VERSION = "topic-taxonomy-v2"
FAMILIES = ("person_or_group", "work_or_franchise", "activity", "field", "genre_or_style",
            "culture_or_tradition", "object_or_product", "place_or_environment",
            "experience", "abstract_subject", "aesthetic", "social_or_cultural_phenomenon")


def enum(values):
    return dict(type="string", enum=list(values))


DIMENSIONS = ("specificity", "independence", "commitment", "persistence", "diversity", "rival")
LEVELS = ("low", "medium", "high", "unknown")


def gate_topics(profile, questions):
    """Only an independent child can be a follow-up. No transfer of a Yes."""
    by_id = {c["id"]:c for c in profile if c.get("topic_status") == "ask"}
    subjects = {_norm(by_id[q["claim_ids"][0]]["subject"]):q for q in questions
                if q["category"] == "topic" and q["claim_ids"][0] in by_id}
    emitted, visiting = set(), set()
    ordered = []
    def visit(q):
        if q["id"] in emitted:
            return
        if q["category"] == "topic" and q["claim_ids"][0] in by_id:
            visiting.add(q["id"])
            claim = by_id[q["claim_ids"][0]]
            for p in claim.get("parents", []):
                parent = subjects.get(_norm(p))
                if parent and parent["id"] not in visiting:
                    visit(parent)
                    q = dict(q,requires_yes=parent["id"])
                    break
            visiting.remove(q["id"])
        ordered.append(q)
        emitted.add(q["id"])
    for q in questions:
        visit(q)
    delivery.visible_questions(ordered,{})
    return ordered


def project(rows, decisions):
    indexed = {d["id"]:d for d in decisions}
    for d in decisions:
        if d["status"] in ("ask","inferred") and (
                d["tier"] != "independent" or d["strength"] !=
                ("moderate" if d["status"]=="ask" else "strong")):
            raise ValueError("Ineligible active topic")
    profile = base.project(rows,decisions)
    for c in profile:
        d = indexed[c["topic_id"]]
        for field in ("family","tier","parents","dimensions","basis","removal","counts"):
            c[field] = d[field]
    validate_claims([{k:c[k] for k in sol.CLAIM["properties"]} for c in profile],
                    [dict(id=k) for k in {i for r in rows for i in r["ids"]}])
    questions = gate_topics(profile, cq.assemble(profile,base.choices(profile),rows))
    base.validate_deck(profile,questions)
    return dict(model=MODEL, claims=profile, questions=questions,
                subordinate_ids=[d["id"] for d in decisions if d["tier"]=="subordinate"
                                 and d["strength"] in ("moderate","strong")])


def design_for(rows, fingerprint, meta):
    return dict(version=VERSION, model=MODEL, input=fingerprint, ranked=len(rows),
                claims=cp.digest(rows), metadata=cp.digest(meta),
                code={f.name:cr.recall.sha(f) for f in map(Path, (
                    __file__,tm.__file__,base.__file__,cp.__file__,cq.__file__,
                    cr.__file__,sol.__file__,delivery.__file__))})


def locked(path,dest,snapshot=None):
    rows, fingerprint = cp.frozen(path)
    seal = cr.recall.load(dest/"freeze.json")
    meta = tm.metadata(rows,fingerprint,snapshot)
    if (any(seal.get(k)!=v for k,v in design_for(rows,fingerprint,meta).items())
            or seal["output"] != cr.recall.sha(dest/"new.json")
            or any(cr.recall.sha(dest/name)!=v for name,v in seal["artifacts"].items())):
        raise ValueError("Changed topic run, code or claims")
    decisions = cr.recall.load(dest/"decisions.json")
    output = cr.recall.load(dest/"new.json")
    if output != project(rows,decisions):
        raise ValueError("Mismatch between decisions and active concepts")
    return output
