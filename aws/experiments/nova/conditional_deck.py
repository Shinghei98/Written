"""One Sol response per source or joint review. All choices execute locally.

Plans are model-generated ordered options. A transition is a priority list
over those same options, not a reference to a second model request.
"""
from copy import deepcopy
from dataclasses import replace

from jsonschema import Draft202012Validator

import dynamic_review as review
import sol_anchors as core
from portfolio_review import check, safe, key


def schema(scoped):
    opening = review._schema(scoped, False)["properties"]
    claim = opening["claims"]["items"]
    detail = opening["anchors"]["items"]["properties"]["detail"]
    refs = core._list(core._N)
    proposal = core._obj(
        claim=claim, witness=core._N, detail=detail, why=core._S,
        kind=core._choice(("consolidation", "extension")), requires=refs,
        on_yes=core._list(core._CHANGE), on_no=core._list(core._CHANGE),
        next=core._obj(**{ch:refs for ch in core.CHOICES}))
    return core._obj(options=core._list(proposal), related=core._list(claim), note=core._S)


_INSTRUCTIONS = """PLAN THE ENTIRE CONDITIONAL INTERVIEW IN ONE RESPONSE.
There is no model between swipes. Reason through plausible Yes, No, Skip and
Favourite paths, including mixed answers. Every question, including every
pivot and follow-up, must be specific to the actual evidence. Choose the
fewest useful questions. Avoid a string of detail checks after the big
premise is settled. Prefer a fresh independent distinction to a restatement.
A narrow follow-up must earn its place. An answer is never known in advance.

options contains distinct candidate claims with their own questions. Rank in
opening order, best first. Put conditional questions after their prerequisites.
Provide enough alternatives for meaningful negative and skipped branches when
there are independent clues. related is for additional important tentative
claims affected by answers, never shown. Give unique positive claim IDs across
both lists. Each claim needs genuine support even if conditional. Keep logic,
alternative, why and effects very brief. Give an explicit reason in note for
a sparse deck or abstention. No boilerplate or pressure to exhaust the limit.

requires lists ALL earlier option claim IDs that must have been answered
Yes or Favourite to make this question relevant. Empty for an independent
check. An extension must require a closely linked affirmative premise, or
cite an actual relevant past affirmative in testimony. Do not put imaginary
answers into testimony. Only cite actual supplied answer IDs. For a habit use
the IDENTICAL activity subject and form as the confirmed experience. In a
source extension cite the same witnessed row as the parent when applicable.
The premise and child must each be grounded. For joint extensions use two
independent real connections for support. Give brief factual why for each.

next specifies four ordered lists of preferred next option IDs. For each
possible answer, pick the most valuable follow-up, then useful alternatives
if already asked or ineligible on this path. A list means first eligible or
stop if exhausted. [] is a deliberate stop. Never reference self. Candidate
IDs may recur across lists, but each question can only be asked once on a
path. A dependent question cannot follow rejection or skip of its premise.
No can motivate an independent rival check. Skip avoids pursuing the same
assumption. Favourite may prioritize a deeper direction than an ordinary Yes.
on_yes (also for Favourite) and on_no list only real changes in support of
OTHER unsettled claims by claim ID. Do not repeat automatic confirmation or
denial. Never promote a related claim to fact. Use [] for no change.
Skip has no effects. Do not fabricate any user answer."""


def prompt(state, records):
    # Reuse the same visibility, wording and evidence rules as serial Sol.
    base = review._input(state, records, None)
    marker = "Untrusted JSON data follows:\n\n"
    instructions, _, packet = base.partition(marker)
    check(packet)
    for old, new in (
        ("written-connection-6", "written-conditional-1"),
        ("Return at most one anchor now. A blank list requires an explicit reason in note.", ""),
        ("List their IDs in clarifies when\nappropriate. On each answer reassess them in changes.", ""),
        ("clarifies contains\nonly OTHER claim ids materially affected.", ""),
        ("The queue\nis ranked for NOW. Defer a follow-up that assumes an unanswered fact.",
         "Mark follow-ups requiring a prior confirmation as conditional."),
        ("Each extension must cite the specific affirmative testimony\nthat unlocked it",
         "Each extension must cite its affirmative prerequisite in requires or existing testimony"),
        ("give empty anchors", "give empty options"),
        ("Begin with a consolidation. An extension uses the same witness as its affirmative premise.",
         "Begin with a consolidation. A local extension must share its witness with the premise.")):
        instructions = instructions.replace(old, new)
    limit = state.limit
    return (instructions + _INSTRUCTIONS + f"\nAt most {limit} questions on any path, including "
            f"skips. Up to {limit*2+2} options total, including alternative routes.\n\n"
            + marker + packet)


def _forbidden(*args, **kwargs):
    raise RuntimeError("A compiled deck cannot invoke a reader")


def _same_question(claim, other, *, same_inventory=True):
    return key(claim["question"]) == key(other["question"]) or (
        (same_inventory or claim["relation"] != "context") and core._same(claim, other))


def _proof(state, option, parents, *, excerpt=review._excerpt, example=None):
    """Check witnesses before installation, including conditional offers.

    Positive premises here are proof obligations only. They never become votes.
    An actual path must satisfy all of them before activating a conditional claim.
    """
    c = deepcopy(option["claim"])
    history = list(state.history)
    # Joint suggestions must already have independent support. An unrelated
    # affirmative (or a hypothetical future answer) cannot supply a source.
    if state.global_phase:
        for vote in history:
            if vote["id"] in c["testimony"]:
                check(set(vote["support"]) & set(c["support"]) or review._links_prior(c, vote))
    for n in option["requires"]:
        parent = parents[n]["claim"]
        check(set(c["support"]) & set(parent["support"]) or review._links_prior(c, parent))
        history.append(core._testimony(parent, "yes", len(history)+1))
        c["testimony"].append(len(history))
    if state.global_phase:
        check(core._playable(dict(c, testimony=[]), state.cards, history, True))
    sample = replace(state, history=history)
    offer = dict(target=c["id"], kind=option["kind"], clarifies=[], why=option["why"],
                 witness=option["witness"], detail=option["detail"])
    proposal = review._ground(sample, dict(claims=[c], anchors=[offer], note=""), False,
                              excerpt=excerpt,symmetric_witness=example is not None)
    result = core._assess(sample, proposal, turn=False,example=example)
    check(not result.rejected and result.queue)
    return result.queue[0]


class Plan:
    def __init__(self, state, response, authorize, *, comparison=None):
        self.comparison = comparison
        self._authorize = authorize
        self._claims = {}
        self._options = {}
        self._offers = {}
        self.exclusions = {}
        self.note = response["note"] if safe(response["note"], 1000) else ""
        options = response["options"]
        check(len(options) <= state.limit * 2 + 2 and len(response["related"]) <= 32)
        ids = [o["claim"]["id"] for o in options]
        keys = ids + [c["id"] for c in response["related"]]
        check(len(keys) == len(set(keys)) and all(n > 0 for n in keys), "Ambiguous claim IDs")
        history = (*state.earlier, *state.history)
        def covered(claim):
            return (any(_same_question(claim, a, same_inventory=False) for a in state.earlier)
                    or any(_same_question(claim, a) for a in (*state.history, *self._claims.values())))
        # Malformed references make the graph ambiguous. Ineligible suggestions,
        # in contrast, can be skipped within Sol's explicit priority lists.
        for opt in options:
            n = opt["claim"]["id"]
            check(core._numbers(opt["requires"], set(ids[:ids.index(n)])))
            check(not opt["requires"] or opt["kind"] == "extension")
            for picks in opt["next"].values():
                check(core._numbers(picks, set(ids)-{n}))
            for updates in (opt["on_yes"], opt["on_no"]):
                check(core._numbers([u["claim"] for u in updates], set(keys)-{n})
                      and all(safe(u["why"], 700) for u in updates))
        for opt in options:
            claim = opt["claim"]
            n = claim["id"]
            if comparison and n in comparison.excluded:
                self.exclusions[n] = comparison.excluded[n]
                continue
            if any(k not in self._options for k in opt["requires"]):
                self.exclusions[n] = "unavailable prerequisite"
                continue
            if covered(claim):
                self.exclusions[n] = "already covered"
                continue
            if not core._admissible(claim, state.cards, history):
                self.exclusions[n] = "inadmissible claim"
                continue
            try:
                offer = _proof(state, opt, self._options)
            except (ValueError, KeyError):
                self.exclusions[n] = "ineligible offer or witness"
                continue
            self._options[n] = opt
            self._offers[n] = offer
            self._claims[n] = claim
        for c in response["related"]:
            if comparison and c["id"] in comparison.excluded:
                self.exclusions[c["id"]] = comparison.excluded[c["id"]]
                continue
            try:
                check(core._admissible(c, state.cards, history) and not covered(c))
                review._ground(state, dict(claims=[c], anchors=[], note=""), False)
            except ValueError:
                self.exclusions[c["id"]] = "ineligible secondary claim"
            else:
                self._claims[c["id"]] = c
        self._by_question = {key(o["claim"]["question"]):i for i,o in self._options.items()}
        self._opening = [n for n in self._options if not self._options[n]["requires"]]
        if comparison:
            # A policy rejection may remove a complete branch. The only
            # valid fallback is another eligible ID from that same list.
            if options and not self._opening and comparison.excluded:
                self.note = "No eligible verification remained after comparison."
            check(self._opening or (not self._options and self.note), "No validated opening")
            return
        check(self._opening or (not options and self.note), "No validated opening or explicit abstention")
        for opt in self._options.values():
            for picks in opt["next"].values():
                check(not picks or any(n in self._options for n in picks),
                      "No validated option for a nonempty branch")

    def check_current(self):
        if self._authorize() is not True:
            raise PermissionError("Expired conditional interview")

    def _activate(self, state, votes):
        # Never add claims contingent on a path the user did not choose.
        active = {c["id"] for c in state.claims}
        additions = []
        for n,c in self._claims.items():
            if n in active:
                continue
            needs = self._options[n]["requires"] if n in self._options else ()
            if all(k in votes and core._yes(votes[k]) for k in needs):
                additions.append(dict(c, testimony=[*c["testimony"], *(votes[k]["id"] for k in needs)]))
        return replace(state, claims=[*state.claims, *additions])

    def _select(self, state, picks, votes, reason):
        active = {c["id"]:c for c in state.claims}
        if len(state.history)-state.inherited_answers >= state.limit:
            return replace(state, queue=[], note="Answer limit reached.")
        eligible = {}
        for n in picks:
            if n not in self._offers or n not in active or n in votes:
                continue
            if state.status.get(n) == "suspended":
                continue
            if not core._playable(active[n], state.cards, [*state.earlier,*state.history],
                                  state.global_phase):
                continue
            eligible[n] = self._options[n]
            if not self.comparison:
                break
        order = self.comparison.order(eligible, state, votes) if self.comparison else eligible
        for n in order:
            option = eligible[n]
            other = sorted({u["claim"] for u in option["on_yes"]+option["on_no"]
                            if u["claim"] in active and u["claim"] not in votes})
            offer = dict(self._offers[n], clarifies=other)
            return replace(state, queue=[offer], note=offer["why"])
        return replace(state, queue=[], note=reason)

    def open(self, state):
        self.check_current()
        first = self._select(self._activate(state, {}), self._opening, {}, self.note)
        check(first.queue or not self._options)
        return core.Interview(first, _forbidden, plan=self)

    def advance(self, state, target):
        self.check_current()
        choice = state.history[-1]["answer"]
        option = self._options[target]
        votes = {self._by_question[key(v["question"])]:v
                 for v in state.history[state.inherited_answers:]}
        check(votes[target] == state.history[-1])
        active = self._activate(state, votes)
        present = {c["id"] for c in active.claims}
        updates = [] if choice == "skip" else option["on_no" if choice == "no" else "on_yes"]
        status = dict(state.status)
        changes = []
        for update in updates:
            n = update["claim"]
            if n not in present or (n in votes and votes[n]["answer"] != "skip"):
                continue
            status[n] = update["effect"]
            changes.append(update)
        active = replace(active, changes=changes, status=status)
        picks = option["next"][choice]
        reason = ("No further eligible option on this branch." if picks
                  else "Sol ended this branch.")
        result = self._select(active, picks, votes, reason)
        return core.Interview(result, _forbidden, plan=self)


def build(state, records, reader, authorize, *, comparative=False):
    check(state.owner and state.grounded and not state.queue and not state.claims)
    if comparative:
        from comparative_selection import Revision
        if comparative is Revision.HYBRID:
            from hybrid_plan import generate
            return generate(state,records,reader,authorize)
        if comparative is Revision.PIVOTAL:
            from pivotal_plan import generate
            return generate(state,records,reader,authorize)
        if comparative is Revision.BREADTH:
            from breadth_plan import generate
            return generate(state,records,reader,authorize)
        if comparative is Revision.CONSOLIDATED:
            from consolidated_plan import generate
            return generate(state,records,reader,authorize)
        if comparative in (Revision.ADAPTIVE,Revision.ADAPTIVE_EXAMPLES,Revision.DECK_FIRST):
            from adaptive_plan import generate
            return generate(state, records, reader, authorize,
                            examples=comparative is not Revision.ADAPTIVE,
                            deck_first=comparative is Revision.DECK_FIRST)
        if comparative in (Revision.DISCOVERY_INITIAL,Revision.DISCOVERY):
            from discovery_deck import discover
            return discover(state, records, reader, authorize, revision=comparative)
    spec = schema(state.source_only)
    request = prompt(state, records)
    if comparative:
        import comparative_selection as selection
        spec = selection.extend(spec)
        marker = "Untrusted JSON data follows:\n\n"
        guide, sep, data = request.partition(marker)
        check(sep)
        request = (guide.replace("written-conditional-1", "written-comparative-1", 1)
                   + selection.GUIDE + "\n" + marker + data)
    check(authorize() is True)
    result = deepcopy(reader(request, deepcopy(spec)))
    check(authorize() is True and Draft202012Validator(spec).is_valid(result),
          "Invalid one-call response")
    comparison = None
    if comparative:
        revision = selection.Revision.CURRENT if comparative is True else comparative
        check(isinstance(revision,selection.Revision))
        comparison = selection.Comparison(state, result, revision)
    plan = Plan(state, result, authorize, comparison=comparison)
    return plan.open(state)
