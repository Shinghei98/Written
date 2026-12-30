"""One connection, one exact card tree, one atomic local installation.

The success event is install(), after the receiver has all possible questions.
A last tap settles its direct proposition locally. Only the subsequent portrait
handoff needs a final reassessment that cannot change another card in the deck.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, replace
from math import isfinite
from threading import RLock
from time import monotonic
from uuid import uuid4

import sol_anchors as core
from portfolio_review import check, digest, SOURCE_QUESTION_LIMIT
from speculative_interview import SpeculativeSession


@dataclass(frozen=True)
class Card:
    token: str
    question: str
    kind: str
    why: str


@dataclass(frozen=True)
class _Route:
    interview: core.Interview
    target: int | None
    card: Card | None
    children: tuple = ()

    def public(self):
        if self.card is None:
            return None
        return dict(question=self.card.question, kind=self.card.kind, why=self.card.why,
                    branches={c:self.children[i].public() if self.children else None
                              for i,c in enumerate(core.CHOICES)})


def _seal(node, others, left, seen=frozenset()):
    """Fail closed on absent edges, including a blank response mistaken for a stop."""
    check(node.result is not None and not node.failed and not node.busy)
    s = node.result._state
    check(not s.global_phase and len(s.history) == SOURCE_QUESTION_LIMIT-left)
    offers = core.Session._visible(s, others)
    if not offers:
        # Previously settled by another source, or an explicit Sol abstention.
        check(not s.rejected and (s.queue or s.note), "Unverified stop")
        return _Route(node.result, None, None)
    q = offers[0]
    target = q["target"]
    claim, = [c for c in s.claims if c["id"] == target]
    question = core.key(claim["question"])
    check(question and question not in seen, "Repeated display question")
    card = Card(uuid4().hex, claim["question"], q["kind"], q["why"])
    if left == 1:
        return _Route(node.result, target, card)
    check(node.target == target and set(node.children) == set(core.CHOICES))
    edges = []
    for choice in core.CHOICES:
        branch = node.children[choice]
        check(branch.result is not None)
        child = branch.result._state
        expected = core._record(s,target,choice)
        check(child.cards is s.cards and child.leads is s.leads
              and child.history == expected.history and child.limit == s.limit
              and child.status.get(target) == expected.status.get(target)
              and branch.result._reader is node.result._reader, "Wrong branch")
        for c in s.claims:
            if any(core._same(c,t) and (not s.grounded or t["answer"] != "skip")
                   for t in s.history):
                check(child.status.get(c["id"]) == s.status.get(c["id"]), "Changed prior vote")
        edges.append(_seal(branch, others, left-1, seen | {question}))
    return _Route(node.result, target, card, tuple(edges))


class SourceDeck:
    """Single-use local source animation controller. Prepare on a worker.

    authorize must check the exact owner, consent, import and answer revision,
    including both saves when applicable. Invalidate on replacement. Pass the
    host's absolute monotonic deadline, including time already spent importing.
    No deadline is needed for offline replay. Calls to swipe never use a reader.
    """
    def __init__(self, reader, *, authorize, workers=16, deadline=None, previous=()):
        check(callable(authorize) and callable(reader))
        check(deadline is None or type(deadline) in (int,float) and isfinite(deadline))
        self._lock = RLock()
        self._authorize = authorize
        self._deadline = deadline
        self._phase = "idle"
        self._ticket = uuid4().hex
        self._cursor = None
        self._delivery = None
        self._pending = None
        self._settled = None
        self._settling = False
        self._scheduler = SpeculativeSession(
            reader, authorize=self._eligible, workers=workers, depth=SOURCE_QUESTION_LIMIT-1,
            prefill_turns=SOURCE_QUESTION_LIMIT-1, cover_repeats=False)
        # Use the existing source-to-source suppression filter. Prior private
        # evidence never goes into the new source request.
        for source in previous:
            check(type(source) is core.Interview and not source._state.global_phase)
            group, = {core._group(r["source"]) for r in source._state.cards}
            check(group not in self._scheduler._session._sources)
            self._scheduler._session._sources[group] = source

    def __enter__(self):
        return self

    def __exit__(self,*_):
        self.close()

    def _stop(self, phase):
        self._phase = phase
        self._delivery = self._cursor = self._pending = self._settled = None

    def _eligible(self):
        # Called by background readers while they hold a scheduler lock.
        # Never take that lock while holding this controller's state lock.
        with self._lock:
            if self._phase in ("expired","revoked","failed","closed",
                               "withheld","no_evidence","unavailable"):
                return False
            try:
                current = self._authorize() is True
            except Exception:
                current = False
            if not current:
                self._stop("revoked")
            elif (self._phase in ("idle","preparing","prepared") and
                  self._deadline is not None and monotonic() >= self._deadline):
                self._stop("expired")
            else:
                return True
            return False

    def close(self):
        with self._lock:
            self._stop("closed")
        self._scheduler.close(wait=False)

    @property
    def state(self):
        with self._lock:
            self._eligible()
            return self._phase

    def _prepare_tree(self, cards, *, opener=None):
        job = self._scheduler
        job._connect(cards, opener=opener)
        remaining = None if self._deadline is None else max(0, self._deadline-monotonic())
        check(job.wait_ready(SOURCE_QUESTION_LIMIT-1, remaining), "Incomplete prediction")
        with job._cv:
            job._check()
            root = job._roots[job._active]
            return _seal(root, job._others[job._active], SOURCE_QUESTION_LIMIT)

    def prepare(self, cards):
        """Return the full payload or None. Never report success from a first offer."""
        with self._lock:
            if not self._eligible():
                return None
            check(self._phase == "idle")
            self._phase = "preparing"
        job = self._scheduler
        try:
            sealed = self._prepare_tree(cards)
            tree = sealed.public()
            payload = dict(ticket=self._ticket, limit=SOURCE_QUESTION_LIMIT, tree=tree)
            stamp = digest(payload)
        except Exception:
            with self._lock:
                if self._eligible():
                    self._stop("failed")
            job.close(wait=False)
            return None
        with self._lock:
            if not self._eligible():
                return None
            if tree is None:
                self._phase = "empty"
                self._settled = sealed.interview
                return None
            self._cursor = sealed
            self._delivery = stamp
            self._phase = "prepared"
            return payload

    async def load(self, cards):
        """Nonblocking local delivery. Only the returned Card signals success.

        The host may stop waiting even if the provider's opening read is stuck.
        A late callback cannot activate a timed-out or cancelled import.
        """
        remaining = None if self._deadline is None else max(0, self._deadline-monotonic())
        try:
            payload = await asyncio.wait_for(asyncio.to_thread(self.prepare, cards), remaining)
        except TimeoutError:
            with self._lock:
                if self._phase in ("idle", "preparing", "prepared"):
                    self._stop("expired")
            self._scheduler.close(wait=False)
            return None
        except asyncio.CancelledError:
            self.close()
            raise
        if payload is None:
            return None
        with self._lock:
            try:
                return self.install(payload)
            except ValueError:
                if self._phase in ("expired", "revoked", "closed"):
                    return None
                raise

    def install(self, payload):
        """Receiver-side commit. Only a current, intact delivery can end preparation."""
        with self._lock:
            check(self._eligible() and self._phase == "prepared", "No current deck")
            check(digest(payload) == self._delivery, "Stale or incomplete delivery")
            check(self._eligible())
            self._phase = "ready"
            return self._cursor.card

    def current(self):
        with self._lock:
            if not self._eligible() or self._phase not in ("ready","playing"):
                return None
            return self._cursor.card

    def swipe(self, token, choice):
        """Advance local immutable state. None means this source is finished."""
        with self._lock:
            card = self.current()
            check(card is not None and token == card.token and choice in core.CHOICES,
                  "Stale or invalid swipe")
            route = self._cursor
            if not route.children:
                self._pending = route.interview._pending_for(route.target, choice)
            else:
                child = route.children[core.CHOICES.index(choice)]
                if child.card is not None:
                    self._cursor = child
                    self._phase = "playing"
                    return child.card
                self._settled = child.interview
            self._phase = "finished"
            self._cursor = None
            return None

    def testimony(self):
        """Only actual taps, even when the final reassessment is pending."""
        with self._lock:
            check(self._eligible())
            if self._pending:
                return deepcopy(self._pending._state.history)
            active = self._settled or (self._cursor.interview if self._cursor else None)
            return deepcopy(active._state.history) if active else []

    def handoff(self):
        """Finalize claims off the swipe path, before any combined review.

        A failed final reassessment leaves the exact final answer available for
        retry. The resulting interview has no further visible source offers.
        """
        with self._lock:
            check(self._eligible() and self._phase in ("finished","empty"))
            check(not self._settling)
            pending = self._pending
            self._settling = True
        try:
            result = pending.resume() if pending else self._settled
            with self._lock:
                check(self._eligible())
                self._pending = None
                self._settled = result
                return core.Interview(replace(result._state,queue=[]),result._reader)
        finally:
            with self._lock:
                self._settling = False
