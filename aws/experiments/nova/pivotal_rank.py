"""Stable, path-local selection over a validated interview graph.

Only the closed plan participates. The trailing inventory can neither earn
priority nor be a prerequisite for a swipe.
"""
import unicodedata

from conditional_deck import Plan
from consolidated_plan import ConsolidatedPlan, evidence_units
import sol_anchors as core


def _text(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _evidence(cards, refs):
    """Count a field only when it adds an independent observation."""
    units, sources = evidence_units(cards, refs)
    actions = {}
    for n in refs:
        row = cards[n-1]
        events, _ = evidence_units(cards, (n,))
        if events:
            actions.setdefault(_text(row["action"]), set()).update(events)

    def diverse(groups):
        return any(a-b and b-a for a in groups.values() for b in groups.values())

    return units, diverse(sources), diverse(actions)


class PivotalPlan(ConsolidatedPlan):
    @staticmethod
    def _identity(c):
        return (_text(c["subject"]), c["form"], c["relation"],
                tuple(sorted(c["support"])) if c["relation"] == "context" else ())

    def __init__(self, state, result, authorize):
        super().__init__(state, result, authorize)
        self._proof_units = {n:_evidence(state.cards, o["claim"]["support"])
                             for n,o in self._options.items()}
        self._effects = {
            n:{choice:{u["claim"]:u["effect"] for u in o["on_"+choice]
                       if u["claim"] in self._claims} for choice in ("yes", "no")}
            for n,o in self._options.items()}

    def _available(self, n, answers, skipped):
        rule = self.rules[n]
        return (n not in answers and rule["family"] not in skipped
                and all(answers.get(i) in ("yes", "favourite") for i in rule["requires"])
                and all(answers.get(i) == "no" for i in rule["after_no"]))

    def _impact(self, n, state, answers, skipped):
        """Count each unresolved proposition once, regardless of fan-out.

        A label repeated on both outcomes makes no distinction. Merely
        listing a member or a destination doesn't change that proposition.
        """
        effects = self._effects[n]
        changed = set()
        for child in effects["yes"].keys() | effects["no"].keys():
            if child in answers:
                continue
            prior = state.status.get(child)
            outcomes = []
            for choice in ("yes", "no"):
                needs = self._options.get(child, {}).get("requires", ())
                active = all((choice if i == n else answers.get(i)) in ("yes", "favourite")
                             for i in needs)
                outcomes.append(effects[choice].get(child, prior) if active else prior)
            if outcomes[0] != outcomes[1]:
                changed.add(child)

        routes = set()
        unlocked = set()
        if len(answers)+1 < state.limit:
            for choice, dest in self.rules[n]["next"].items():
                if dest == -1:
                    continue
                path = {**answers, n:choice}
                avoid = skipped | {self.rules[n]["family"]} if choice == "skip" else skipped
                updates = effects.get("yes" if choice == "favourite" else choice, {})
                vote = core._testimony(self._claims[n], choice, len(state.history)+1)
                history = [*state.earlier, *state.history, vote]
                for child in self._options:
                    rule = self.rules[child]
                    conditional = n in rule["requires"] or n in rule["after_no"]
                    if not conditional and child != dest:
                        continue
                    if not self._available(child, path, avoid):
                        continue
                    status = updates.get(child, state.status.get(child))
                    if status == "suspended" or (status == "weakened" and
                                                self.comparison.ratings[child]["strength"] <= 1):
                        continue
                    if not core._playable(self._claims[child], state.cards, history, state.global_phase):
                        continue
                    if conditional:
                        unlocked.add(child)
                    if child == dest:
                        routes.add(child)
        return len(changed | unlocked), len(changed), bool(unlocked), len(routes) > 1

    def _select(self, state, picks, votes, reason):
        # Keep the original admission, activation, evidence, prior-answer
        # and weakened-strength checks. Compare eligible proposals without
        # taking their incidental serialization order as a preference.
        answers = {i:v["answer"] for i,v in votes.items()}
        last = next(reversed(answers), None)
        target = self.rules[last]["next"][answers[last]] if last is not None else None
        if target == -1 or len(votes) >= state.limit:
            return Plan._select(self, state, [], votes, "End of branch.")
        skipped = {self.rules[i]["family"] for i,a in answers.items() if a == "skip"}
        used, _ = evidence_units(state.cards, [r for v in state.history
                                               if v["answer"] != "skip" for r in v["support"]])

        def rank(n):
            rule = self.rules[n]
            c = self._options[n]["claim"]
            units, sources, actions = self._proof_units[n]
            impact, changes, opens, diverges = self._impact(n, state, answers, skipped)
            unlocked = last in rule["requires"] or last in rule["after_no"]
            ratings = self.comparison.ratings[n]
            # An independently corroborated direct check can be more useful
            # than a single proposed side effect. Preserve the option value
            # of verifications that actually unlock new follow-ups.
            return (state.status.get(n) == "weakened", *self._priority(n),
                    n != target, not unlocked, state.status.get(n) != "strengthened",
                    not opens, not (impact or sources or actions), not (units-used),
                    len(units) < 2, not sources, not actions,
                    -impact, -changes, not diverges,
                    -ratings["significance"], -ratings["distinctiveness"],
                    -ratings["strength"], -ratings["uncertainty"],
                    -len(units-used), _text(c["subject"]), c["relation"], c["form"],
                    _text(c["question"]))

        candidates = [n for n in (self._options if votes else picks)
                      if self._available(n, answers, skipped) and state.status.get(n) != "suspended"]
        for n in sorted(candidates, key=rank):
            chosen = Plan._select(self, state, [n], votes, reason)
            if chosen.queue:
                return chosen
        return Plan._select(self, state, [], votes, reason)
