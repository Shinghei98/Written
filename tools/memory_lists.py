"""Presentation of sealed claims. List membership never changes a claim or a swipe."""
from datetime import datetime
import json
from pathlib import Path

from written_ontology.v1 import diagnosticity, scoring


_RESOURCE = Path(__file__).resolve().parents[1] / "Written/Resources/memory-sections.json"
SECTIONS = {row["id"]: row["title"] for row in json.loads(_RESOURCE.read_text(encoding="utf-8"))}
_MUSIC = {"performer": ("performers",), "composer": ("composers",),
          "performer_composer": ("composers", "performers")}
LIST_CLASSES = frozenset((*_MUSIC, "franchise", "work", "influencer", "travel_experience"))


def lists_for(tag, classification):
    """Route the verified proposition. An unknown role or travel purpose stays broad."""
    kind, relation = tag.get("type"), tag.get("relationship")
    if kind == "work":
        return [SECTIONS["franchises" if classification == "franchise" else "works"]]
    if relation == "experience":
        visit = kind == "place" and tag.get("action") == "visited"
        trip = kind in ("activity", "event") and classification == "travel_experience"
        return [SECTIONS["travel_experiences" if visit or trip else "other_experiences"]]
    if kind in ("person", "group") and relation == "interest":
        if tag.get("domain") == "Music" and classification in _MUSIC:
            return [SECTIONS[key] for key in _MUSIC[classification]]
        if classification == "influencer":
            return [SECTIONS["influencers"]]
    return [SECTIONS["concepts" if kind == "concept" else "other_interests"]]


def metadata(report, claim, index):
    tag = claim.get("ontology") or {}
    entry = report.get("eligibility", {}).get(claim.get("draft_key", claim["id"]), {})
    decisions = entry.get("decisions", [])
    decision = decisions[0] if len(decisions) == 1 else {}
    result = dict(memory_lists=lists_for({"relationship": claim["kind"], **tag},
                                         decision.get("list_class")), evidence_score=None)
    if not (decision.get("readings") and report.get("snapshot") and
            {"type", "relationship", "action", "basis"} <= tag.keys()):
        return result
    ids = claim["ids"]
    roles = {}
    for group in decision["readings"]:
        for position in group["ids"]:
            if (type(position) is not int or not 1 <= position <= len(ids)
                    or ids[position-1] in roles or group["role"] not in diagnosticity.ROLES):
                raise ValueError("Invalid ranked Memory citation")
            roles[ids[position-1]] = group["role"]
    result["evidence_score"] = scoring.direct_support([index[i] for i in ids], roles, tag,
        claim["confidence"], datetime.fromisoformat(report["snapshot"]).date())
    return result
