"""Ordinal evidence and interview-value checks for one-response plans.

Ratings are Sol's assessments, not measured probabilities. Keep this metadata
outside the evidence ledger, the owner's answers, and the client payload.
"""
from enum import Enum

import dynamic_review as review
import sol_anchors as core
from portfolio_review import key, safe
from written_ontology import observation_rows


class Revision(Enum):
    """Freeze selection semantics independently of the paid request."""
    INITIAL = "comparative-v1"
    CURRENT = "comparative-v2"
    DISCOVERY_INITIAL = "discovery-v1"
    DISCOVERY = "discovery-v2"
    ADAPTIVE = "adaptive-v1"
    ADAPTIVE_EXAMPLES = "adaptive-v2"
    DECK_FIRST = "adaptive-v3"
    CONSOLIDATED = "consolidated-v1"
    BREADTH = "breadth-v1"
    PIVOTAL = "pivotal-v1"
    HYBRID = "hybrid-v1"


def clean_explanations(packet):
    """Normalize padding in generated annotations only, after schema validation.

    Never edit questions, literal witness excerpts, evidence, answer or claim IDs.
    Leave control characters and other prohibited material for the safety checks.
    """
    def trim(obj, *fields):
        for field in fields:
            obj[field] = obj[field].strip(" ")

    trim(packet,"note")
    for opt in packet["options"]:
        trim(opt,"why")
        trim(opt["claim"],"alternative","logic")
        for effect in opt["on_yes"]+opt["on_no"]:
            trim(effect,"why")
    for claim in packet["related"]:
        trim(claim,"alternative","logic")


GUIDE = """INTERVIEW SELECTION. Discover broadly, ask selectively. Your task is to learn
what matters about this person quickly. Compare credible rival interpretations
of the most distinctive evidence before choosing a small set. Consider both
what would consolidate the evidence and what could extend it. Include a
direct check of taste, motivation or context in the comparison where useful.
Prefer the most informative specific scope over either trivia or a generic
umbrella. A surprising experience can win when it explains a real pattern.

For every claim (including related), give the strongest ordinary rival in
alternative. In logic give a short factual justification. Ask whether the same
records would be unsurprising if that rival were true. Separate evidence for the
subject from evidence for the relationship to it. Compare concentration and
contrasts with this person's other actions. Many parts of one object, repeated
exposure or a shared word alone cannot establish a new personal role.
Use the following bridge fields:
- role is same for the meaning, ownership, completion or attribution of the
  recorded act or plan, or taste for its subject. Use different for a distinct
  personal activity, role or ambition beyond the observed one. Consuming,
  acquiring, depicting or following something and personally doing the activity
  it concerns are different. A person's role cannot be taken from a credit.
- basis: exposure = subject merely appears, focus = selective engagement,
  episode = the action or plan itself places the owner in that role,
  process = evidence specific to personally doing/preparing the activity that
  the ordinary rival would struggle to explain, answer = an explicit affirmative
  experience of that activity in testimony or required by this branch.
  Experience and habit require episode, process or answer. For episode or
  process put a short verbatim distinguishing clue from one
  supporting row's content in cue (episode may also cite an action).
  Otherwise use an empty string.
  A different activity needs process or answer. Intensity or breadth of
  consumption alone is focus, never process. For process the cue must go
  beyond just naming the subject. For answer use the same canonical subject
  and form as the affirmative experience. A topic match across sources
  alone cannot supply this missing link. If weak, ask about the underlying
  interest or actual event instead, only if that is worth asking.
- Respect contradicting observations. Keep an unverified hypothesis tentative.
  Never pass a speculative role forward via a related claim.

For each serious option assess the exact question at the earliest eligible
point. Use these ordinal values honestly. Do not add scores together.
strength: weak, credible, strong evidence for this interpretation.
distinctiveness: incidental, specific, diagnostic relative to the rival.
uncertainty: settled, slight, open after all known answers.
reach: single fact, cluster of observations, or organizing premise (use single,
cluster, organizing). Do not count duplicates or invented downstream claims.
significance: detail, meaningful, central to knowing this person.
yes and no: none, local or broad impact on understanding under each answer.
Don't spend a card on weak, incidental, settled or trivial proposals or those
with no useful resolution in one direction. A single important fact can win.
Avoid manufacturing support to satisfy a quota. One safe anchor can be enough.

Rank options and each next list by the expected benefit of both answers
relative to the best remaining alternative. Reconsider residual uncertainty,
overlap, credibility and significance after each answer, even on fallback
paths. A denial removes that assumption and can make the meaning of the same
evidence worth clarifying. It does not support a different activity. After a
skip prefer an independent clue. Reuse the same next option if it still wins.
Stop when further checks add little. No forced pivots or claims kept solely to
inflate reach. Keep evaluations compact. Provide no private reasoning trace.
"""


SCALES = {
    "strength": ("weak", "credible", "strong"),
    "distinctiveness": ("incidental", "specific", "diagnostic"),
    "uncertainty": ("settled", "slight", "open"),
    "reach": ("single", "cluster", "organizing"),
    "significance": ("detail", "meaningful", "central"),
    "yes": ("none", "local", "broad"),
    "no": ("none", "local", "broad"),
}


def extend(spec):
    def add(obj, name, value):
        obj["properties"][name] = value
        obj["required"].append(name)
    option = spec["properties"]["options"]["items"]
    claim = option["properties"]["claim"]
    add(claim, "bridge", core._obj(role=core._choice(("same","different")),
        basis=core._choice(("exposure","focus","episode","process","answer")), cue=core._S))
    spec["properties"]["related"]["items"] = claim
    add(option, "value", core._obj(**{name:core._choice(values) for name,values in SCALES.items()}))
    return spec


def evidence_gap(state, claim, bridge, parents, revision, *, inventory=False):
    """Check provenance of the model's distinction. The model judges semantics."""
    excerpt=review._phrase_excerpt if revision is Revision.DISCOVERY else review._excerpt
    basis = bridge["basis"]
    if bridge["role"]=="different" and basis not in ("process","answer"):
        return "unsupported role change"
    # One appearance can justify a scoped attribution check about the very
    # action we saw. It cannot support a change of role or general preference.
    scoped = bridge["role"]=="same" and claim["relation"]=="context"
    if basis=="exposure" and (revision is Revision.INITIAL or not scoped):
        return "mere exposure"
    if basis=="exposure":
        # Without a stronger cue, the entire subject of a context check
        # must be in the observed content and the question. A citation to
        # one shared word cannot introduce a new role or an abstract topic.
        subject = claim["subject"]
        if (not safe(subject) or not key(subject)
                or (not inventory and not excerpt(claim["question"],subject))
                or not any(1<=n<=len(state.cards) and
                           state.cards[n-1]["source"] not in core.prep.PERSONALITY_PROVIDERS and
                           excerpt(observation_rows.grounding_text(state.cards[n-1]),subject)
                           for n in claim["support"])):
            return "unobserved attribution subject"
    if claim["relation"] in ("experience","habit") and basis=="focus":
        return "attention alone cannot distinguish participation"
    if basis in ("episode","process"):
        cue = bridge["cue"]
        if not safe(cue,180) or not key(cue):
            return "missing role cue"
        if basis=="process" and set(key(cue).split()) <= set(key(claim["subject"]).split()):
            return "role cue merely repeats the subject"
        for row_id in claim["support"]:
            if not 1 <= row_id <= len(state.cards):
                continue
            row = state.cards[row_id-1]
            if row["source"] in core.prep.PERSONALITY_PROVIDERS:
                continue
            text = observation_rows.grounding_text(row)
            if basis=="process" and key(cue)==key(row["action"]):
                continue
            if excerpt(text,cue) or (basis=="episode" and excerpt(row["action"],cue)):
                return None
        return "unverified role cue"
    if basis=="answer":
        # Parent votes are conditional obligations. Plan validates them and
        # only activates the child after an actual affirmative on this path.
        cited = [a for a in (*state.earlier,*state.history)
                 if a["id"] in claim["testimony"] and core._yes(a)]
        if not any(a["relation"]=="experience" and core._subject(a)==core._subject(claim)
                   for a in [*parents,*cited]):
            return "no linked affirmative experience"
    return None


class Comparison:
    def __init__(self, state, packet, revision=Revision.CURRENT):
        self.revision = revision
        if revision is Revision.CURRENT:
            clean_explanations(packet)
        self.excluded, self.ratings = {}, {}
        by_id = {o["claim"]["id"]:o["claim"] for o in packet["options"]}
        def assess(claim, parents):
            reason = evidence_gap(state, claim, claim.pop("bridge"), parents, revision)
            if reason:
                self.excluded[claim["id"]] = reason
        for option in packet["options"]:
            claim, value = option["claim"], option.pop("value")
            n = claim["id"]
            assess(claim, [by_id[i] for i in option["requires"] if i in by_id])
            self.ratings[n] = {k:scale.index(value[k]) for k,scale in SCALES.items()}
            for dimension, rank in self.ratings[n].items():
                if rank==0 and dimension!="reach":
                    self.excluded.setdefault(n, "insufficient "+dimension)
        for claim in packet["related"]:
            assess(claim, [])

    def order(self, options, state, votes):
        """Return the non-dominated candidates first while respecting branch order.

        Sol breaks tradeoffs. Never draw a candidate from another route. Reduce
        reach when the supporting observations have already been clarified.
        """
        used = {n for vote in votes.values() if vote["answer"]!="skip" for n in vote["support"]}
        def rank(n):
            grades = self.ratings[n].copy()
            if set(options[n]["claim"]["support"]) <= used:
                grades["reach"] = 0
            if state.status.get(n)=="weakened":
                grades["strength"] = max(0,grades["strength"]-1)
            return tuple(grades.values()) if grades["strength"] else None
        scores = {n:score for n in options if (score:=rank(n)) is not None}
        frontier = [n for n,b in scores.items() if not any(
            a!=b and all(x>=y for x,y in zip(a,b)) for a in scores.values())]
        if self.revision is Revision.INITIAL or len(scores)<2 or len(votes)+1>=state.limit:
            return frontier
        # Compare the opportunity cost of reordering, too. A later, higher
        # rated candidate may already be the planned continuation. Moving it
        # first can irreversibly remove the earlier question. Keep Sol's
        # preference when all four routes preserve the higher-rated option
        # and the reverse is not true. Never add edges to a generated plan.
        first = next(iter(scores))
        def preserves(parent, child):
            proposal = options[parent]
            if any(u["claim"]==child and u["effect"] in ("suspended","weakened")
                   for u in proposal["on_yes"]+proposal["on_no"]):
                return False
            return all(branch and branch[0]==child for branch in proposal["next"].values())
        if first not in frontier and all(preserves(first,n) and not preserves(n,first)
                                         for n in frontier):
            return [first, *frontier]
        return frontier
