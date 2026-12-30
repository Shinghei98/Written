"""An in-memory interview over a reviewed graph. The host owns consent and storage."""
from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from portfolio_review import Portfolio, check, digest, distinct_from_prior, safe
from written_ontology import interview_selection
from written_ontology.question_concepts import question_id


class Interview:
    """One local session. Undo back to a question to correct its answer."""

    def __init__(self, portfolio: Portfolio, cards):
        portfolio.current()
        self._portfolio = portfolio
        self._scope = portfolio.scope
        self._snapshot = portfolio.binding
        self._cards = deepcopy(list(cards))
        self._answers = {}
        self._session = uuid4().hex
        self._turn = 0
        # Validate the whole graph, including branches outside the interview horizon.
        interview_selection.choose(self._cards, {}, limit=self._scope.limit)
        actions = {(source, action) for _, source, action, _ in portfolio.rows.values()}
        for card in self._cards:
            check(card.get("snapshot") == self._snapshot, "card from another portfolio")
            if "prior_gate" in card:
                gate = card["prior_gate"]
                check(isinstance(gate, dict) and set(gate) == {"question", "answer", "context"}
                      and any(all(a[k] == v for k, v in gate.items()) for a in portfolio.prior),
                      "unconfirmed prior")
            check(safe(card["question"], 180) and "context" in card)
            check(distinct_from_prior(portfolio, card["question"], card["context"]), "previously answered question")
            check(set(card["sources"]) <= portfolio.visible)
            ctx = card["context"]
            if ctx is not None:
                check(isinstance(ctx, dict) and set(ctx) == {"source", "action"})
                check(all(type(v) is str and v for v in ctx.values()))
                check(ctx["source"] in card["sources"] and (ctx["source"], ctx["action"]) in actions)
        self._by_id = {c["id"]: c for c in self._cards}
        self._binding = digest([self._scope.binding(), self._snapshot, self._cards])
        self._current()

    @property
    def binding(self):
        """Stable identity of the reviewed graph, scope and portfolio snapshot."""
        return self._binding

    def _current(self):
        self._portfolio.current()
        check(self._portfolio.scope == self._scope and self._portfolio.binding == self._snapshot,
              "interview superseded")

    def _offer(self):
        key = interview_selection.choose(self._cards, self._answers, limit=self._scope.limit)
        if key is None:
            return None, None
        # A stale tap cannot apply after an undo, even when the wording repeats.
        token = digest([self._binding, self._session, self._turn, list(self._answers.items()), key])
        return key, {"id": token, "question": self._by_id[key]["question"]}

    def next(self):
        """Return a public question with its opaque tap ID, or None when finished."""
        self._current()
        _, offer = self._offer()
        self._current()
        return offer

    def answer(self, id: str, choice: str):
        """Accept only the current offer. Favourite retains emphasis while opening Yes."""
        self._current()
        check(type(choice) is str and choice in ("yes", "no", "skip", "favourite"))
        key, offer = self._offer()
        check(offer is not None and type(id) is str and id == offer["id"], "stale interview tap")
        self._current()
        self._answers[key] = choice
        self._turn += 1

    def undo(self):
        """Remove the most recent tap, including a skip, and invalidate its token."""
        self._current()
        if self._answers:
            previous = self._answers.copy()
            previous.popitem()
            self._current()
            self._answers = previous
            self._turn += 1

    def summary(self):
        """Effective answers for Portfolio(prior=...). A context stays a scoped qualifier."""
        self._current()
        prior = []
        for key, choice in self._answers.items():
            if choice == "skip":
                continue
            card = self._by_id[key]
            question = card["question"]
            prior.append(dict(owner=str(self._scope.owner), id=question_id(question),
                              question=question, answer=choice, sources=list(card["sources"]),
                              context=deepcopy(card["context"])))
        self._current()
        return prior
