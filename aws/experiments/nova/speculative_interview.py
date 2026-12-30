"""Owner-local, bounded lookahead for the full Sol interview.

The injected reader must be thread safe. A warm branch is an immutable result
of Pending.resume() on the exact pre-answer interview. Forecasts can neither
call Session.answer nor supply testimony to another connection. Only the
serialized host path below changes the real session.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Condition, RLock
from time import monotonic

import sol_anchors as core
from portfolio_review import check


@dataclass(eq=False)
class _Node:
    result: core.Interview | None = None
    pending: core.Pending | None = None
    target: int | None = None
    children: dict = field(default_factory=dict)
    standby: dict = field(default_factory=dict)
    busy: bool = False
    failed: bool = False
    completed: int = 0


class ReviewUnavailable(RuntimeError):
    """Exact answer retained. The host can explicitly retry with resume()."""


class SpeculativeSession:
    """One session per user. Never reuse after a model, policy or owner change.

    New connections start warming immediately after their opening review.
    focus() returns to a connected source. prepare() can change which eligible
    card is currently visible. record() commits the answer before any wait.
    resume() joins an existing job or returns the exact cached result. The
    blocking answer() combines both calls. No fallback question on a miss.
    """
    def __init__(self, reader, *, authorize, workers=4, depth=2, extra=0,
                 limit=3, prefill_turns=None, cover_repeats=True):
        check(callable(reader) and callable(authorize))
        check(type(cover_repeats) is bool)
        self._cover_repeats = cover_repeats
        self._alternate = {}
        check(type(workers) is int and workers > 0)
        check(type(depth) is int and depth in (1, 2))
        check(type(extra) is int and 0 <= extra <= len(core.CHOICES)**depth)
        check(prefill_turns is None or type(prefill_turns) is int and prefill_turns >= 0)
        self._host = RLock()
        self._cv = Condition()
        self._authorize = authorize
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="forecast")
        self._workers = workers
        self._depth = depth
        self._extra = extra
        self._cap = prefill_turns
        self._closed = False
        self._roots = {}
        self._others = {}
        self._turns = {}
        self._enabled = set()
        self._active = None
        self._running = 0
        self._stats = Counter()
        self._chosen = None
        self._retry = False

        def approved_read(prompt, schema):
            with self._cv:
                self._check()
            reply = reader(prompt, schema)
            with self._cv:
                self._check()
            return reply

        self._session = core.Session(approved_read, limit=limit)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _check(self):
        # Called with _cv held. Authorization is a fast local check, including
        # the host's owner, consent and inference configuration generation.
        if not self._closed:
            try:
                if self._authorize() is True:
                    return
            except Exception:
                pass
            self._invalidate()
        raise PermissionError("Speculation session closed or permission changed")

    def _invalidate(self):
        self._closed = True
        self._roots.clear()
        self._others.clear()
        self._alternate.clear()
        self._enabled.clear()
        self._chosen = None
        self._cv.notify_all()

    def close(self, *, wait=True):
        with self._cv:
            self._invalidate()
        self._pool.shutdown(wait=wait, cancel_futures=True)

    def stats(self):
        with self._cv:
            return dict(self._stats, running=self._running)

    def _sync(self):
        """Snapshot only the answers used by the cross-source duplicate filter."""
        s = self._session
        self._active = s._active
        self._others = {k:s._other_answers(k) for k in self._roots}
        self._alternate.clear()
        if not self._cover_repeats or len(self._roots) < 2:
            return
        # Earlier independent connections may resolve a later personal
        # question. Only change scheduling. Never pass their claims to a
        # source reader, assume a particular answer or reorder its offers.
        earlier = []
        for key, root in self._roots.items():
            if root.result is None:
                continue
            state = root.result._state
            claims = {c["id"]:c for c in state.claims}
            visible = core.Session._visible(state, self._others[key])
            if len(visible) > 1:
                c = claims[visible[0]["target"]]
                if c["relation"] != "context" and any(core._same(c,a) for a in earlier):
                    self._alternate[key] = visible[1]["target"]
            earlier.extend(claims[q["target"]] for q in visible
                           if claims[q["target"]]["relation"] != "context")

    def connect(self, cards, *, prepare=True):
        return self._connect(cards, prepare=prepare)

    def _connect(self, cards, *, prepare=True, opener=None):
        with self._host:
            with self._cv:
                self._check()
                check(self._chosen is None)
            # Do not hold the scheduler lock while opening another connection.
            if opener is None:
                state = self._session.connect(cards)
            else:
                state = self._session._adopt(opener(cards, self._session.reader))
            with self._cv:
                self._check()
                source = self._session._active
                if self._roots.pop(None, None) is not None:
                    self._roots = {k:_Node(result=v) for k,v in self._session._sources.items()}
                    self._turns = {k:len(v._state.history) for k,v in self._session._sources.items()}
                    self._enabled.clear()
                self._turns[source] = 0
                self._roots[source] = _Node(result=self._session._current())
                self._sync()
                self._enabled.discard(source)
                if prepare:
                    self._enabled.add(source)
                    self._expand(source, self._roots[source])
                self._pump()
                return state

    def focus(self, source):
        """Resume an earlier connection before the combined review."""
        with self._host, self._cv:
            self._check()
            key = core._group(source)
            check(self._chosen is None and key in self._roots and key is not None)
            self._session._active = key
            self._session._revision += 1
            self._sync()
            self._enabled.add(key)
            self._expand(key, self._roots[key])
            self._pump()
            return self._session.review()

    def personality(self, cards, *, prepare=True):
        with self._host:
            with self._cv:
                self._check()
                check(self._chosen is None and self._session._global is None)
                # Predictions from the source layer never become global inputs.
                self._enabled.clear()
                for node in self._roots.values():
                    node.children.clear()
                    node.standby.clear()
                    node.target = None
            state = self._session.personality(cards)
            with self._cv:
                self._check()
                self._roots = {None:_Node(result=self._session._current())}
                self._turns = {None:0}
                self._sync()
                if prepare:
                    self._enabled.add(None)
                    self._expand(None, self._roots[None])
                self._pump()
                return state

    def review(self):
        with self._host, self._cv:
            self._check()
            return self._session.review()

    def offers(self):
        with self._host, self._cv:
            self._check()
            return self._session.offers()

    @staticmethod
    def _child(parent, target, choice):
        return _Node(pending=parent._pending_for(target, choice))

    def _expand(self, key, node, preferred=None):
        visible = core.Session._visible(node.result._state, self._others[key])
        ids = [q["target"] for q in visible]
        target = preferred if preferred in ids else next(iter(ids), None)
        if node.target != target:
            node.children = node.standby.pop(target, {})
            node.target = target
        if target is not None and not node.children:
            node.children = {choice:self._child(node.result, target, choice)
                             for choice in core.CHOICES}
        reserve = self._alternate.get(key)
        if (node is self._roots[key] and reserve in ids and reserve != target
                and node is not self._chosen):
            if reserve not in node.standby:
                node.standby = {reserve:{ch:self._child(node.result,reserve,ch)
                                         for ch in core.CHOICES}}
        else:
            node.standby.clear()

    def prepare(self, token=None):
        """Prime the displayed offer, defaulting to the highest eligible one."""
        with self._host, self._cv:
            self._check()
            check(self._chosen is None)
            preferred = None
            if token is not None:
                matches = [n for n,t in self._session.offers().items() if t == token]
                check(len(matches) == 1, "Offer has expired")
                preferred = matches[0]
            self._enabled.add(self._active)
            self._expand(self._active, self._roots[self._active], preferred)
            self._pump()

    def _frontier(self, key, root):
        """Breadth first. Optional deeper speculation follows completion order."""
        if root.result is None:
            yield 0, root
            return
        if key not in self._enabled or root.target is None:
            return
        self._expand(key, root, root.target)
        if self._cap is None or self._turns[key] < self._cap:
            for group in root.standby.values():
                for child in group.values():
                    yield self._depth+2, child
        parents = [root]
        for level in range(1, self._depth+2):
            if self._cap is not None and self._turns[key]+level > self._cap:
                return
            if level > self._depth:
                parents = [p for p in parents if core.Session._visible(
                    p.result._state, self._others[key])][:self._extra]
            ready = []
            for parent in parents:
                if parent is not root:
                    self._expand(key, parent)
                for child in parent.children.values():
                    yield level, child
                    if child.result is not None:
                        ready.append(child)
            parents = sorted(ready, key=lambda x:x.completed)

    def _pump(self):
        """Keep the executor queue bounded. Never anticipate the actual choice."""
        if self._closed:
            return
        jobs = []
        for key, root in self._roots.items():
            for level,node in self._frontier(key, root):
                if node.result is None and not node.busy and not node.failed:
                    jobs.append((level, key != self._active, node))
        jobs.sort(key=lambda row:row[:2])
        for _,_,node in jobs[:self._workers-self._running]:
            node.busy = True
            self._running += 1
            self._stats["started"] += 1
            self._pool.submit(self._run, node)
        self._cv.notify_all()

    def _run(self, node):
        result = None
        try:
            result = node.pending.resume()
        except Exception:
            # Never propagate the reader's data or diagnostics to another tap.
            pass
        with self._cv:
            self._running -= 1
            node.busy = False
            if self._closed:
                return
            try:
                self._check()
            except PermissionError:
                return
            if not any(node is item for k, root in self._roots.items()
                       for _,item in self._frontier(k,root)):
                self._stats["discarded_in_flight"] += 1
            elif result is None:
                node.failed = True
                self._stats["failed"] += 1
            else:
                self._stats["completed"] += 1
                node.completed = self._stats["completed"]
                node.result = result
                if node is self._chosen and self._active in self._enabled:
                    self._expand(self._active, node)
            self._pump()

    def readiness(self):
        """The answer names that are ready for the currently prepared card."""
        with self._cv:
            self._check()
            check(self._chosen is None)
            return tuple(k for k,v in self._roots[self._active].children.items()
                         if v.result is not None)

    def wait_ready(self, depth=1, timeout=None):
        """An explicit start gate. A failed or incomplete prefill cannot pass."""
        check(type(depth) is int and 1 <= depth <= self._depth)
        deadline = None if timeout is None else monotonic()+timeout
        with self._cv:
            self._check()
            key = self._active
            root = self._roots[key]
            target = root.target
            while True:
                self._check()
                if (self._chosen is not None or self._active != key or
                        self._roots.get(key) is not root or root.target != target or
                        self._cap is not None and self._turns[key]+depth > self._cap):
                    return False
                if target is None:
                    return not core.Session._visible(root.result._state, self._others[key])
                missing = [n for level,n in self._frontier(key,root)
                           if level <= depth and n.result is None]
                if not missing:
                    return True
                if any(n.failed for n in missing):
                    return False
                if not self._cv.wait(None if deadline is None else max(0, deadline-monotonic())):
                    return False

    def record(self, token, answer):
        """Commit only the exact answer, detach all siblings and join the chosen job."""
        with self._host, self._cv:
            self._check()
            check(self._chosen is None)
            target = self._session._record_answer(token, answer)
            key = self._active
            parent = self._roots[key]
            group = parent.children if target == parent.target else parent.standby.get(target,{})
            node = group.get(answer)
            if node is None:
                node = _Node(pending=self._session._pending)
            node.failed = False
            self._roots[key] = self._chosen = node
            self._retry = False
            self._turns[key] += 1
            hit = node.result is not None
            self._stats["hits" if hit else "misses"] += 1
            if node.busy:
                self._stats["joined"] += 1
            if hit:
                self._expand(key, node)
            self._pump()
            return hit

    def resume(self, timeout=None):
        with self._host, self._cv:
            self._check()
            node = self._chosen
            check(node is not None)
            if node.failed and self._retry:
                self._retry = False
                node.failed = False
                self._pump()
            if not self._cv.wait_for(lambda: node.result is not None or node.failed or self._closed,
                                     timeout=timeout):
                raise TimeoutError("Answer retained. Review in progress")
            self._check()
            if node.failed:
                self._retry = True
                raise ReviewUnavailable("Answer retained. Review failed")
            stage = self._session._apply(node.result)
            self._chosen = None
            self._sync()
            self._pump()
            return stage

    def answer(self, token, answer, *, timeout=None):
        with self._host:
            self.record(token, answer)
            return self.resume(timeout)
