"""One interview over evidence-backed propositions, with an independent fine inventory."""
from collections import Counter
from copy import deepcopy

from jsonschema import Draft202012Validator

import adaptive_plan as adaptive
import sol_anchors as core
from portfolio_review import check, encode, safe


def schema(scoped,limit):
    spec=adaptive.schema(scoped,deck_limit=limit)
    group=core._obj(target=core._N,scope=core._choice(["personal","mixed","instrumental"]),
                    choice=core._N,members=core._list(core._N),why=core._S,rival=core._S)
    for key in ("plan","inventory"):
        section=spec["properties"][key]
        section["properties"]["groups"]=core._list(group)
        section["required"].append("groups")
    fields=spec["properties"]["plan"]["properties"]
    fields["groups"]["maxItems"]=fields["claims"]["maxItems"]
    # Put the comparison before the questions in the structured response.
    plan=spec["properties"]["plan"]
    plan["required"]=["claims","links","groups","questions","note"]
    plan["properties"]={k:fields[k] for k in plan["required"]}
    return spec


MATCH="""Your client has five minutes. Learn what they choose to do, care about, have
experienced and might enjoy sharing with someone. Keep the full discovery pass
independent of interview value. Imagine having to spend the ONLY question wisely.

For each plausible cluster distinguish what was observed, tentative individual
claims and the broadest concrete personal proposition that explains the pattern.
Do not equate mentions with attachments. A single interaction naming multiple
subjects can be suggestive, but it remains one event. No counting several
derived claims as corroboration. A calendar plan is not attendance. Access or
ownership is not participation, a transaction alone cannot be an episode of
using an item. A specialized practice aid can be a process cue. Check actual
use via context when only access is known and coverage may be incomplete.
With a recognizable trip ask about going to the destination before an individual
reservation or stop. Do not infer attendance at every stop from a trip answer.

groups expresses the consolidated understanding. Each group target is the ID
of an independently grounded claim in the SAME section. That claim itself
expresses the broader proposition and cites the original diagnostic rows.
members lists OTHER related claim IDs, not row IDs. List representative distinct
facets, never more evidence for the target. No need to group every item. A
standalone important ground truth may have members=[]. Use one group per
target. Put a group in plan for EVERY proposed question, including conditional
ones. Only reference plan IDs there. Put important unasked consolidations in
inventory.groups, even with no cards. These can refer to related claims in
either section. Each why briefly states the personal distinction at stake.
Each rival names an ordinary alternative. No hidden reasoning. Keep both short.

scope classifies the proposition, not the topic or the job.
personal = reveals chosen enjoyment, pursuit, experience or affiliation.
instrumental = mainly verifies professional duties, coursework, technical tools,
logistics, a credential, incidental exposure or an obligation. Discover these
internally. NEVER ask them, even after a skip or denial. A single saved tutorial
doesn't tell us whether using its tool is personally meaningful.
mixed = possible obligation but the evidence also suggests a voluntary pursuit,
significant personal project or formative experience. For mixed, choice must
point to a supporting row bearing a concrete sign of personal engagement.
If no such signal, use instrumental. Otherwise choice=0 for any non-mixed group.

Compare the strongest personal verifications across unrelated clusters. Prefer
independent clues, uncertain but well-founded distinctions, personal relevance,
distinctiveness and conversational value. Decide what each answer changes.
A skill or travel detail with many records should lose to a more illuminating
personal premise. Keep genuine extensions and independently grounded alternatives.
Apply the same bar on every route. Pivot to a distinct worthwhile interest after
Skip. End when alternatives are weak. Don't use branch count as a goal.
Prefer short, ordinary questions, one recognizable subject, no reciting lists
or examples. Use the two-witness topic detail for a short inferred subject.
Keep specific discoveries even when no card survives. Answer effects and
prerequisites apply only to named propositions. No automatic group confirmation.

For the inventory use concise subjects and few diagnostic citations. Omit
redundant cues when focus is literal. Avoid repeating titles in notes.
Keep annotations sparse and well within the response allowance."""


def prompt(state,records,*,inventory_guide=None):
    import json
    marker="Untrusted JSON data follows:\n\n"
    guide,sep,raw=adaptive.prompt(state,records,deck_first=True,
        separate_inventory=inventory_guide is not None).partition(marker)
    check(sep)
    guide=guide.replace("written-adaptive-3","written-consolidated-1",1)
    packet=json.loads(raw)
    if state.global_phase:
        start=guide.index("Earlier leads are [source,")
        end=guide.index("].",start)+2
        guide=guide[:start]+"""Earlier leads are [source,subject,form,relation,status,support,
counterevidence,testimony,group scope or empty]. The original evidence is
present. Earlier answers have priority on the exact propositions they answer.
Only emit genuinely new or materially refined cross-source conclusions in this
stage, including ones too uncertain to ask about. Each needs independent
support from at least two non-Personality connections. Preserve all previous
source inventories by reference. Do not recreate their individual contents."""+guide[end:]
        packet["source_leads"]=[
            [c["source"],c["subject"],c["form"],c["relation"],c["assessment"],c["support"],
             c["against"],c["testimony"],c.get("consolidation",{}).get("scope","")]
            for c in state.leads]
    else:
        start=guide.index("Prior claims\nare grouped as")
        end=guide.index("Use earlier",start)
        guide=guide[:start]+"""Prior claims are selected consolidated leads, each
[subject,relation,status,scope]. A source without groups supplies its individual
leads. Only actual testimony settles a proposition. """+guide[end:]
        for entry,prev in zip(packet["source_leads"],state.leads,strict=True):
            chosen=[c for c in prev["claims"] if "consolidation" in c] or prev["claims"]
            entry["claims"]=[[c["subject"],c["relation"],c["assessment"],
                                c.get("consolidation",{}).get("scope","")] for c in chosen]
    match=MATCH
    if inventory_guide is not None:
        guide=guide.replace("written-consolidated-1","written-breadth-1",1)
        match=MATCH.partition("For the inventory use concise subjects")[0]+inventory_guide
    return guide+match+"\n\n"+marker+encode(packet)


def evidence_units(cards,refs):
    units=set()
    sources={}
    for i in refs:
        c=cards[i-1]
        if c["source"] in core.prep.PERSONALITY_PROVIDERS:
            continue
        event=c.get("event")
        unit=("event",event) if event is not None else ("row",i)
        units.add(unit)
        sources.setdefault(core._group(c["source"]),set()).add(unit)
    return units,sources


def independent(cards,refs):
    _,sources=evidence_units(cards,refs)
    return any(a-b and b-a for a in sources.values() for b in sources.values())


def _groups(section):
    ids={c["i"] for c in section["claims"]}
    counts=Counter(g["target"] for g in section["groups"])
    return {g["target"]:deepcopy(g) for g in section["groups"]
            if g["target"] in ids and counts[g["target"]]==1
            and safe(g["why"],350) and safe(g["rival"],350)}


class ConsolidatedPlan(adaptive.AdaptivePlan):
    def __init__(self,state,result,authorize):
        self.groups=_groups(result["plan"])
        super().__init__(state,result,authorize,examples=True)
        self.groups.update(_groups(result["inventory"]))
        if state.global_phase:
            for i,c in list(self._claims.items()):
                if not independent(state.cards,c["support"]):
                    check(i not in self._options)
                    del self._claims[i]
                    self.exclusions[i]="needs independent evidence from two connections"
        for i,g in list(self.groups.items()):
            if i not in self._claims:
                del self.groups[i]
                continue
            claim=self._claims[i]
            units,sources=evidence_units(state.cards,claim["support"])
            g["members"]=list(dict.fromkeys(n for n in g["members"]
                                           if n!=i and n in self._claims))
            g["events"]=len(units)
            g["sources"]=sorted(sources)
            claim["consolidation"]=dict(scope=g["scope"],events=len(units))
        if not self._options and self.card_issues:
            self.note="No eligible personal verification remained."

    def _eligibility(self,state,i,option):
        group=self.groups.get(i)
        if group is None:
            return "missing or ambiguous consolidation"
        refs=option["claim"]["support"]
        units,_=evidence_units(state.cards,refs)
        if state.global_phase and not independent(state.cards,refs):
            return "requires two independent connections"
        if group["scope"]=="instrumental":
            return "instrumental, keep internal"
        if group["scope"]=="mixed":
            row=group["choice"]
            if row not in refs or state.cards[row-1]["source"] in core.prep.PERSONALITY_PROVIDERS:
                return "no cited personal engagement"
        if len(units)<2:
            self.comparison.ratings[i]["reach"]=0
        return None

    def _priority(self,i):
        return (self.groups[i]["scope"]!="personal",)


def generate(state,records,reader,authorize):
    spec=schema(state.source_only,state.limit)
    check(authorize() is True)
    result=reader(prompt(state,records),deepcopy(spec))
    check(authorize() is True and Draft202012Validator(spec).is_valid(result))
    return ConsolidatedPlan(state,result,authorize).open(state)
