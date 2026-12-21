"""Project archived assessment records for integrity checks only."""
from __future__ import annotations
import concise_profile as cp
import concept_replay as cr
import run_sol_analysis as sol
from written_ontology.sol_questions import _norm

VERSION = "role-profile-v4"
PERSONAL = ("activity", "occasion", "city")


def admitted(assessed):
    result = []
    for i, review in enumerate(assessed, 1):
        if review["value"]["value"] != "useful":
            continue
        evidence = review["support"]
        if evidence is None:
            c = dict(review["input"])
            if c["category"] in PERSONAL:
                raise ValueError("Missing participation review")
        else:
            if evidence["decision"] == "unsupported":
                continue
            refs = list(dict.fromkeys(evidence["refs"]))
            if not refs or not set(refs) <= set(review["input"]["members"]):
                raise ValueError("Unsupported participation")
            c = dict(category=evidence["category"], subject=evidence["subject"].strip(),
                     reason=evidence["reason"], primary=refs[:1], detail=refs[1:],
                     confidence="supported" if evidence["decision"] == "direct" else "tentative")
        result.append(dict(c, audit=i, usefulness=review["value"]["reason"]))
    return result


def project(rows, items, aliases):
    # Every alias contributes its own linked evidence, counted once per claim.
    redirect = {n: g[0] for g in aliases for n in g[1:]}
    pooled = {}
    for n, item in enumerate(items, 1):
        winner = sol._resolve(items, redirect.get(n, n))
        if winner["category"] != item["category"]:
            raise ValueError("Cannot merge different roles")
        key = (winner["category"], _norm(winner["subject"]))
        bucket = pooled.setdefault(key, dict(winner, primary=[], detail=[], audit_ids=[]))
        bucket["audit_ids"].append(item["audit"])
        for field in ("primary", "detail"):
            bucket[field].extend(item[field])
    result = []
    for (category, name), g in pooled.items():
        main = list(dict.fromkeys(g["primary"]))
        detail = list(dict.fromkeys(n for n in g["detail"] if n not in main))
        primary = [sol._resolve(rows, n) for n in main]
        refs = primary + [sol._resolve(rows, n) for n in detail]
        anchor = min(primary, key=lambda c: c["rank"])
        # Multiple ambiguous accounts never establish participation. A more
        # confident neighboring relationship cannot confer its status either.
        confidence = g["confidence"]
        if not any(c["confidence"] == "supported" for c in primary):
            confidence = "tentative"
        kind = ("experience" if category in PERSONAL else
                anchor["kind"] if category == "private" else "interest")
        sources = sorted({s for c in refs for s in c["sources"]})
        result.append(dict(g, primary=main, detail=detail, label=g["subject"], kind=kind,
                           confidence=confidence, id="C"+cp.digest([category, name])[:24],
                           ids=list(dict.fromkeys(k for r in refs for k in r["ids"])),
                           sources=sources, source_count=len({cr.recall.family(s) for s in sources}),
                           anchor_rank=anchor["rank"], score=anchor["score"],
                           needs_verification=confidence=="tentative" and category in ("activity","occasion")))
    result.sort(key=lambda c: (c["anchor_rank"], c["id"]))
    return [dict(c, rank=i) for i, c in enumerate(result, 1)]


def with_topics(profile, reviewed):
    # Existing named choices and conditional questions take precedence over
    # a topic asking the same thing. Never ask about a group-only detail.
    covered = {_norm(c["subject"]) for c in profile
               if c["category"] in ("creator","artist","genre","activity","cuisine")}
    nested = {n for c in profile if c.get("music_policy")
              for n in c.get("members", []) + c.get("biases", [])}
    fresh = [c for c in reviewed if _norm(c["subject"]) not in covered
             and not set(c["primary"]+c["detail"]) <= nested]
    merged = sorted(profile+fresh, key=lambda c: (c["anchor_rank"], c["id"]))
    return [dict(c, rank=n) for n,c in enumerate(merged,1)]
