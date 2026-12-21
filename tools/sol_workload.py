"""Optional private timings for factual observations and the global investigation.

Set WRITTEN_SOL_TRACE=1 on the worker. Each owner's cache gets sol-workload.jsonl.
Times share a monotonic clock within a run. Concurrent spans must not be added.
Only record fixed event labels, counts and per-run pseudonyms. In particular,
never log CLI output, arbitrary error messages, evidence, or request hashes.
"""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import blake2s, sha256
from itertools import count
import json
import os
import stat
import subprocess
import threading
from time import monotonic_ns


ENABLED = os.environ.get("WRITTEN_SOL_TRACE") == "1"
_origin = monotonic_ns()
_salt = os.urandom(16)
_run = os.urandom(6).hex()
_ids = count(1)
_active = ContextVar("sol_workload", default=None)
_selection = ContextVar("selection_workload", default=None)
_tokens = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")


def _ms():
    return (monotonic_ns() - _origin) // 1000 / 1000


def _tag(key):
    return blake2s(key.encode(), key=_salt, digest_size=8).hexdigest()


def phone_key(batch, token=None):
    """Same import-scoped pseudonyms as the instrumented PhoneCardClock."""
    value = str(batch).lower() + (":" + token if token is not None else "")
    return sha256(value.encode()).hexdigest()[:32]


def prediction_tag(run, stage, qid, info):
    """An unchanged question can acquire a different prediction before the seal."""
    identity = [run, stage, qid, info["receipt_sha256"], info["score_sha256"]]
    return sha256("|".join(identity).encode()).hexdigest()[:32]


def _source(name):
    from prepare_internal_recall import SUPPORTED, PERSONALITY_PROVIDERS
    return name if all(s in SUPPORTED or s in PERSONALITY_PROVIDERS for s in name.split("+")) else "other"


def _write(root, step, **fields):
    # One append per event, including when multiple readers finish at once.
    # Instrumentation must never make an otherwise valid request fail.
    try:
        row = dict(run=_run, ms=_ms(), step=step, **fields)
        if root.is_symlink() or root.stat().st_mode & 0o077:
            return
        fd = os.open(root / "sol-workload.jsonl", os.O_APPEND | os.O_CREAT | os.O_WRONLY |
                     os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            mode = os.fstat(fd).st_mode
            if stat.S_ISREG(mode) and not mode & 0o077:
                os.write(fd, (json.dumps(row, separators=(",", ":")) + "\n").encode())
        finally:
            os.close(fd)
    except OSError:
        pass


def event(project, step, *, source=None, cards=None, **counts):
    if not ENABLED or not hasattr(project, "cache_root"):
        return
    if source:
        counts["source"] = _source(source)
    if cards is not None:
        counts["cards"] = len(cards)
        counts["contributors"] = dict(Counter(_tag(card["_trace"]["request_sha256"]) for card in cards))
    _write(project.cache_root, step, **counts)


@contextmanager
def selection(project, stage):
    """Measure selection from the completed global review."""
    if not ENABLED or not hasattr(project, "cache_root"):
        yield
        return
    state = dict(stage=stage, start=_ms())
    token = _selection.set(state)
    try:
        yield
    finally:
        _selection.reset(token)
        event(project, "selection", **state)


def checkpoint(name):
    state = _selection.get()
    if state is not None:
        state[name] = _ms()


def routing(data, result):
    """Only compact links. All text, feature credits and scores stay in their original receipts."""
    state = _selection.get()
    if state is None:
        return
    try:
        claims = {c["id"]: _tag(data["eligibility"][c.get("draft_key", c["id"])]["panel"])
                  for c in data["claims"]}
        audit = result["ontology"]
        rows = {}
        for r in audit["rows"]:
            rows[_tag(r["proposition"])] = dict(
                term=_tag(r["term_id"]), kind=r["type"], relation=r["relationship"],
                claims=[claims[k] for k in r["claim_ids"]], episodes=r["direct_episodes"],
                support=r["support"], importance=r["importance"],
                decision=r["decision"], card=_tag(r["question_id"]) if r["selected"] else None,
                prediction=prediction_tag(_run, state["stage"], r["question_id"], r)
                    if r["selected"] else None)
        state.update(routes={tag:result["outcomes"].get(k, "withheld") for k,tag in claims.items()},
                     propositions=rows, duplicate_questions=len(audit["duplicates"]),
                     policy=audit["selection_version"], weights=_tag(audit["weights_sha256"]))
    except (KeyError, TypeError, AttributeError):
        state["incomplete"] = True


def delivered(project, step, batch, cards):
    if ENABLED:
        event(project, step, cards=cards, batch=phone_key(batch) if batch else None,
              questions=[_tag(c["id"]) for c in cards])


def queued(job):
    if ENABLED:
        job._queued_ms = _ms()
    return job


@contextmanager
def reader(root, job, priority):
    if not ENABLED:
        yield
        return
    from written_ontology.sol_recall import MODEL, OBSERVATION_MODELS
    model = getattr(job, "model", None)
    ident = next(_ids)
    start = _ms()
    token = _active.set((root, ident))
    try:
        mark("reader_start", queued_ms=getattr(job, "_queued_ms", None), priority=priority,
             task=job.task if job.task in ("vision", "observe", "fusion") else "other",
             model=model if model in (*OBSERVATION_MODELS, MODEL) else "other",
             rows=len(job.cards), images=len(job.images),
             sources=dict(Counter(_source(c.get("source", "")) for c in job.cards)))
        yield
    except BaseException:
        mark("reader_failed", elapsed_ms=round(_ms()-start, 3))
        raise
    else:
        mark("reader_done", elapsed_ms=round(_ms()-start, 3))
    finally:
        _active.reset(token)


def mark(step, **fields):
    active = _active.get()
    if active:
        if "request" in fields:
            fields["request"] = _tag(fields["request"])
        _write(active[0], step, reader=active[1], **fields)


def findings(raw, result):
    if _active.get():
        if "observations" in raw:
            observations = result["observations"]
            mark("decoded", observations=len(observations),
                 unresolved=sum(value == "unresolved" for value in observations.values()))
            return
        # Malformed rows remain in the signed response. Measure accepted
        # findings only, without parsing or handling model text a second time.
        claims = result["claims"]
        mark("decoded", findings=len(claims), clues_chars=sum(len(c["reason"]) for c in claims),
             citations=sum(len(c["ids"]) for c in claims))


def run_cli(args, **options):
    """Observe the arrival of CLI events. A message event is not a first token."""
    active = _active.get()
    if not active:
        return subprocess.run(args, capture_output=True, **options)
    chunks = []
    read_fd, write_fd = os.pipe()

    def collect():
        seen = set()
        with os.fdopen(read_fd, "rb") as pipe:
            for line in pipe:
                chunks.append(line)
                try:
                    msg = json.loads(line)
                except (ValueError, UnicodeError):
                    continue  # The normal transport parser handles malformed events.
                if not isinstance(msg, dict):
                    continue
                kind, fields = msg.get("type"), {}
                if kind in ("item.started", "item.completed"):
                    item = msg.get("item")
                    if not isinstance(item, dict) or item.get("type") != "agent_message":
                        continue
                    kind = "message." + kind.split(".")[1]
                elif kind == "turn.completed":
                    usage = msg.get("usage")
                    if isinstance(usage, dict):
                        fields = {k: usage[k] for k in _tokens if type(usage.get(k)) is int and usage[k] >= 0}
                elif kind not in ("thread.started", "turn.started", "turn.failed"):
                    continue
                if kind not in seen:
                    seen.add(kind)
                    _write(active[0], kind, reader=active[1], **fields)

    monitor = threading.Thread(target=collect, daemon=True)
    monitor.start()
    mark("cli_launch", input_bytes=len(options["input"]))
    try:
        with os.fdopen(write_fd, "wb") as out:
            result = subprocess.run(args, stdout=out, stderr=subprocess.PIPE, **options)
    finally:
        # Never outlive the transport timeout waiting for an inherited pipe.
        monitor.join(timeout=1)
        mark("cli_exit")
    if monitor.is_alive():
        raise subprocess.TimeoutExpired(args[0], options["timeout"])
    result.stdout = b"".join(chunks)
    return result
