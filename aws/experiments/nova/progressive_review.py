"""Explicitly authorized history of completed connections, in connection order."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from uuid import UUID
import sol_anchors as core
from portfolio_review import check, digest
from written_ontology import observation_rows

PERSONALITY = "after_personality"


def _source(state):
    group, = {core._group(c["source"]) for c in state.cards}
    return group


def _revision(owner, destination, states):
    return digest(["connection-history-v1", owner, destination,
                   [[s.cards,s.claims,s.status,s.history] for s in states]])


def _earlier(states):
    """Separate references from the new connection's positive row and answer IDs."""
    answers = []
    for s in states:
        for vote in s.history:
            answers.append(dict(vote, source=_source(s), support=[], id=-len(answers)-1))
    return tuple(answers)


def _summary(s, *, typed=False):
    # Preserve uncertainty, including answers that have been skipped. Detailed
    # raw observations return only at the independently authorized joint stage.
    claims = []
    for c in s.claims:
        claims.append(dict(subject=c["subject"], relation=c["relation"],
                           question=c["question"], assessment=s.status.get(c["id"], "unresolved"),
                           explanation=c["logic"], alternative=c["alternative"]))
        if typed:
            claims[-1]["form"]=c["form"]
        if "consolidation" in c:
            claims[-1]["consolidation"]=deepcopy(c["consolidation"])
    summary = dict(source=_source(s), actions=dict(Counter(c["action"] for c in s.cards)),
                   claims=claims)
    if not claims:
        # Even a source with no viable claim can help interpret a later one.
        summary["observations"] = observation_rows.rows(s.cards)
    return summary


class Background:
    """The trusted host must authorize this exact ordered history and destination.

    This is additional to permission for the newly connected source. Authorize
    checks the owner, order, exact revisions, destination, use and withdrawal
    against live state. No client flags or inferred grants. No fitness reuse.
    """
    def __init__(self, previous, *, owner, destination, authorize, personality=None, typed=False):
        self._typed=typed
        check(type(owner) is str and UUID(owner).int and str(UUID(owner)) == owner)
        check(callable(authorize) and type(destination) is str and destination
              and destination != "health")
        self._owner, self._destination = owner, core._group(destination)
        self._authorize = authorize
        states, seen = [], {self._destination}
        for interview in previous:
            check(type(interview) is core.Interview)
            s = interview.review()
            check(s.owner == owner and not s.global_phase and not s.queue and s.grounded
                  and not s.local_only and not s.rejected)
            source = _source(s)
            check(source not in seen and source != "health" and source not in core.prep.PERSONALITY_PROVIDERS)
            if states or s.prefix_revision is not None:
                check(s.prefix_revision == _revision(owner, source, states),
                      "The prefix used to generate this connection has changed")
            check(s.earlier == _earlier(states), "Prior answers were replaced or reordered")
            check(s.leads == [_summary(past,typed=typed) for past in states], "Previous understanding changed")
            for i, a in enumerate(s.history, 1):
                if typed:
                    # Resolve the signed answer against exactly one proposition,
                    # even when two names share the same unordered terms.
                    c, = [c for c in s.claims if core._testimony(c, a["answer"], i) == a]
                else:
                    c, = [c for c in s.claims if core._same(c, a)]
                check(a == core._testimony(c, a["answer"], i) and a["answer"] in core.CHOICES)
            seen.add(source)
            states.append(s)
        self._states = tuple(states)
        self._revision = _revision(owner, self._destination, states)
        self._personality = None
        if self._destination == PERSONALITY:
            check(isinstance(personality, (list,tuple)) and personality)
            self._personality = digest(personality)
            self._revision = digest([self._revision, self._personality])
        else:
            check(personality is None)

    @property
    def revision(self):
        return self._revision

    def permits(self, owner, destination):
        try:
            return (owner == self._owner and destination == self._destination and
                    self._authorize(owner, destination, self._revision) is True)
        except Exception:
            return False

    def for_source(self, owner, cards):
        dest, = {core._group(c["source"]) for c in cards}
        check(self.permits(owner, dest) and dest != PERSONALITY)
        return [_summary(s,typed=self._typed) for s in self._states], _earlier(self._states)

    def combined(self, personality, reader, *, limit=8, one_call=False, comparative=False):
        """Reindex the original permitted records and actual answers once."""
        import dynamic_review
        def current():
            if not self.permits(self._owner, PERSONALITY):
                raise PermissionError("Combined review unavailable")
        current()
        check(type(limit) is int and 1 <= limit <= 8 and self._states)
        personality = deepcopy(list(personality))
        check(digest(personality) == self._personality, "Personality changed")
        check(personality and all(r["source"] in core.prep.PERSONALITY_PROVIDERS for r in personality))
        cards,history,leads = [],[],[]
        for s in self._states:
            start,offset = len(history),len(cards)
            cards.extend(s.cards)
            for a in s.history:
                history.append(dict(a, id=len(history)+1, support=[i+offset for i in a["support"]]))
            for c in s.claims:
                check(core._admissible(c, s.cards, [*s.earlier,*s.history],
                                       inventory=c.get("internal_only") is True,
                                       example=c.get("validated_detail")))
                leads.append(dict(source=_source(s), subject=c["subject"], form=c["form"],
                                  question=c["question"], relation=c["relation"],
                                  support=[i+offset for i in c["support"]],
                                  against=[i+offset for i in c["against"]],
                                  testimony=[-i if i < 0 else start+i for i in c["testimony"]],
                                  assessment=s.status.get(c["id"], "unresolved")))
                if c.get("internal_only"):
                    # No question paraphrases the proposition in this case.
                    leads[-1].update(explanation=c["logic"], alternative=c["alternative"])
                if "consolidation" in c:
                    leads[-1]["consolidation"]=deepcopy(c["consolidation"])
        cards.extend(personality)
        check(len({c["id"] for c in cards}) == len(cards))
        for row in cards:
            if row["source"] == "location":
                check(row["action"] == "Saved area" and row["date"] is None)
            else:
                core._check_card(row)
        # The ordinary serial route rejects location. Only this separately
        # authorized snapshot may contain the typed, screened city projection.
        records=observation_rows.compact_music(core.direct_claims.investigation(cards).payload)
        def guarded(prompt, schema):
            current()
            response = reader(prompt, schema)
            current()
            return response
        data = dict(records=records, testimony=history, source_leads=leads)
        check(one_call or not comparative)
        if one_call:
            return dynamic_review.open_combined(cards, data, guarded, limit, owner=self._owner,
                                               prefix_revision=self._revision,
                                               comparative=comparative,
                                               local_guard=lambda: self.permits(self._owner, PERSONALITY))
        return dynamic_review.open_combined(cards, data, guarded, limit, owner=self._owner,
                                            prefix_revision=self._revision)
