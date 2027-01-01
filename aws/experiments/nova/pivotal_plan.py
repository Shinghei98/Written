"""One streamed plan and complete inventory. Stable, typed prior propositions."""
from copy import deepcopy
import json

from jsonschema import Draft202012Validator

import breadth_plan as breadth
import evidence_index
import joint_columns
from pivotal_rank import PivotalPlan
from portfolio_review import check, encode

GUIDE = """Use a consistent pass over the full evidence before choosing a question.
For each action family check independent occasions, distinctive single events,
named subjects and evidenced connections between them. Test plausible rival
explanations. Keep stable subject names, forms and relations across mentions.
Prefer literal names in the original language or whole-field references.
Separate experience, continued practice, taste, attachment and following.
Do not collapse distinct works, people, roles, events or levels of specificity.
Evidence IDs are citations, not the identity of a person or work. A skip
leaves truth open. A denial rules out only what was asked.

Compare independent opening checks in the small plan. Prefer a concrete
personal verification that resolves the most consequential uncertainty.
A simple direct check may be best. Favor diagnostic actions over volume.
Represent actual differences between outcomes through links, prerequisites
and routes within the plan. On confirmation explore a newly justified facet,
on denial drop dependent assumptions, on favourite prioritize depth when
useful, on skip leave the topic. End when no useful check remains. Never
invent follow-ups for variety. The full inventory remains independent."""


def _order(c):
    # Source summaries intentionally have no previous observation offsets.
    key = PivotalPlan._identity(c if "support" in c else dict(c, support=[]))
    return (key, c["assessment"],
            c.get("consolidation", {}).get("scope", ""), c.get("question", ""))


def _packet(state, records, base):
    guide, marker, raw = base.partition("Untrusted JSON data follows:\n\n")
    check(marker and guide.startswith("written-breadth-1\n"))
    packet = json.loads(raw)
    packet["evidence_index"] = evidence_index.index(state, records)
    if state.global_phase:
        # Keep every lead, including annotations, evidence rows and answer offsets.
        # Only change presentation order within each source.
        ordered = sorted(zip(state.leads, packet["source_leads"], strict=True),
                         key=lambda pair: (pair[0]["source"], _order(pair[0]), encode(pair[1])))
        packet["source_leads"] = [row for _, row in ordered]
        guide, packet = joint_columns.pack(guide, packet)
    else:
        guide = guide.replace("selected consolidated leads", "consolidated or updated leads")
        guide = guide.replace("[subject,relation,status,scope]", "[subject,form,relation,status,scope]")
        for entry, prev in zip(packet["source_leads"], state.leads, strict=True):
            rows = prev["claims"]
            if any("consolidation" in c for c in rows):
                rows = [c for c in rows if "consolidation" in c or c["assessment"] != "unresolved"]
            entry["claims"] = [[c["subject"], c["form"], c["relation"], c["assessment"],
                                c.get("consolidation", {}).get("scope", "")]
                               for c in sorted(rows, key=_order)]
    return guide, marker, packet


def prompt(state, records):
    guide, marker, packet = _packet(state, records, breadth.prompt(state, records))
    guide = guide.replace("written-breadth-1", "written-pivotal-1", 1)
    return guide + GUIDE + "\n\n" + evidence_index.GUIDE + "\n\n" + marker + encode(packet)


def generate(state, records, reader, authorize):
    spec = breadth.schema(state.source_only, state.limit)
    check(authorize() is True)
    raw = reader(prompt(state, records), deepcopy(spec))
    check(authorize() is True and Draft202012Validator(spec).is_valid(raw))
    errors = {}
    data = breadth.expand(raw, state.cards, errors)
    plan = PivotalPlan(state, data, authorize)
    for n, message in errors.items():
        check(n not in plan._claims)
        plan.exclusions[n] = message
    return plan.open(state)
