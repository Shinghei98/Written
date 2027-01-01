"""Observe literal source data once, then run one whole-profile investigation.

Cache only model responses, indexed by the exact request and stable input
identities. Rebind integer citations through the current job's validator.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
from enum import IntEnum
from hashlib import sha256
import hmac
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from weakref import WeakValueDictionary

import run_sol_analysis as sol
import sol_workload as workload
import direct_claims
from written_ontology import observation_rows
from written_ontology import sol_recall as recall
from written_ontology.sol_pipeline import _json


class StoryPhase(IntEnum):
    # Gathering (1) belongs to the phone and the queued job.
    READING = 2
    UNDERSTANDING = 3
    CONSOLIDATING = 4


class ReaderSlots:
    """Bound concurrent readers across pilot participants."""
    def __init__(self, limit):
        self.limit = limit
        self.capacity = threading.BoundedSemaphore(limit)
        self.busy = 0

    @contextmanager
    def acquire(self):
        self.capacity.acquire()
        self.busy += 1
        try:
            yield
        finally:
            self.busy -= 1
            self.capacity.release()


_SLOTS = ReaderSlots(sol.reader_count())
_ACTIVE = WeakValueDictionary()
_ACTIVE_LOCK = threading.Lock()


def identity(card):
    # Position in an image upload can change. No other detail may drift.
    scan = {k:v for k,v in card.get("scan", {}).items() if k != "image"}
    body = {k:v for k,v in card.items() if k not in {"id", "scan"}}
    return sha256(_json([body, scan]).encode()).hexdigest()


def observation_tag(card):
    """A stable join within this trace, even when local IDs or captions change."""
    return workload._tag(card["source"] + "|" + (card.get("stable_id") or card["id"]))


def _inventory(root, index, proof):
    # source_index already validated screening. Its rows include any Apple
    # mirror, and aliases always point to an original from the same source.
    plan = proof["screening"]
    prepared = defaultdict(list)
    literal = defaultdict(list)
    originals = {}
    mirrors = Counter()
    for card in index.values():
        source = workload._source(card["source"])
        prepared[source].append(observation_tag(card))
        if not card.get("photo"):
            literal[source].append(observation_tag(card))
        originals[card["id"]] = source
        if card.get("mirror"):
            copy = card["mirror"]
            origin = workload._source(copy["source"])
            originals[copy["id"]] = origin
            mirrors[origin] += 1
    aliases = Counter(originals[k] for k in plan["aliases"].values())

    def counts(field):
        values = Counter()
        for source, n in proof.get(field, {}).items():
            values[workload._source(source)] += n
        return values

    cards = counts("cards_by_source")
    screened = {s: dict(aliases=aliases[s], mirrors=mirrors[s],
                        skipped=n-len(prepared[s])-aliases[s]-mirrors[s])
                for s, n in cards.items()}
    workload._write(root, "inventory",
                    prepared=prepared, literal=literal, screened=screened, cards_by_source=cards,
                    records_by_source=counts("records_by_source"),
                    projected_duplicate_count=proof.get("projected_duplicate_count", 0),
                    uploaded=proof["image_review"]["uploaded"])


def _coverage(job, result, failure=None):
    # One outcome per input, independent of how many valid claims cite it.
    # Reuse identical tags on a cache hit or a later cross-source pass.
    tags = {c["id"]: observation_tag(c) for c in job.cards}
    claims = {workload._tag(i["entry"]["panel"]): [tags[k] for k in i["claim"]["ids"]]
              for i in result.get("items", ())}
    cited = {k for refs in claims.values() for k in refs}
    rows = defaultdict(lambda: defaultdict(list))
    for c in job.cards:
        tag = tags[c["id"]]
        if failure:
            state = "failed"
        elif job.task == "fusion":
            state = "cited" if tag in cited else "uncited"
        else:
            note = result["observations"][c["id"]]
            state = "unresolved" if note == "unresolved" else "observed"
        rows[workload._source(c["source"])][state].append(tag)
    workload.mark("coverage", rows=rows, claims=claims,
                  rejected={failure: 1} if failure else result.get("rejected", {}))


def visual_job(cards, scans, paths):
    """Use full-size, verified images only. Private paths never enter the prompt."""
    # Identical pixels can belong to separate events. Dates, location and
    # acquisition method stay on their own occurrences in the global inventory.
    rows = [[i, observation_rows.ocr_lines(scans[c["id"]])] for i, c in enumerate(cards, 1)]
    return sol.Job("vision", dict(evidence=rows), cards, sol.VISION, tuple(paths))


class Session:
    """One complete import. Private root and secret belong to one project and owner."""
    def __init__(self, root: Path, secret: bytes, *, ontology=sol.DIRECT, exhausted=None, confirmed_swipes=None):
        if ontology != sol.DIRECT:
            raise ValueError("Only direct evidence discovery is supported")
        if len(secret) < 16:
            raise ValueError("Expected an owner-scoped cache secret")
        self.key = hmac.digest(secret, sol.DIRECT.encode(), "sha256")
        self.root = root / self.key.hex()[:24]
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_mode & 0o077:
            raise ValueError("Private response cache required")
        self.stats = defaultdict(Counter)
        self.phases = {}
        self.report_story_phase = None
        self.confirmed_swipes = confirmed_swipes
        self.metrics_lock = threading.Lock()
        self.coverage = []
        self.ontology = ontology
        self.exhausted = set() if exhausted is None else exhausted

    def _signature(self, name, payload):
        return hmac.digest(self.key, _json([name, payload]).encode(), "sha256").hex()

    def _current(self, name):
        path = self.root / name
        if not path.exists():
            return False
        if path.is_symlink() or not path.is_file():
            raise sol.AnalysisError("invalid-cache-path")
        return time.time() - path.stat().st_mtime < 30 * 86400

    def _get(self, name):
        if not self._current(name):
            return None
        envelope = recall.load(self.root / name)
        if not hmac.compare_digest(self._signature(name, envelope["value"]), envelope["mac"]):
            raise sol.AnalysisError("damaged-shared-cache")
        return envelope["value"]

    def _put(self, name, value):
        with TemporaryDirectory(dir=self.root) as tmp:
            src = Path(tmp)/"new"
            recall.document(src, dict(value=value, mac=self._signature(name, value)))
            src.replace(self.root/name)

    def _response_name(self, job, key):
        return self._signature("response", [key, [identity(c) for c in job.cards]]) + ".json"

    def read(self, job, cache, verify):
        with workload.reader(self.root.parent, job, 0):
            try:
                result = self._read_packet(job, cache, verify)
            except Exception as exc:
                if workload.ENABLED:
                    code = str(exc) if isinstance(exc, sol.AnalysisError) else ""
                    known = {"invalid-envelope", "rate-limit", "network", "reader-timeout", "superseded"}
                    _coverage(job, {}, code if code in known else "reader-failed")
                raise
            if workload.ENABLED:
                _coverage(job, result, "invalid-photo-response" if "failures" in result.get("extraction", {}) else None)
            return result

    def _read_packet(self, job, cache, verify):
        prepared = sol._request_key(job)
        key = prepared[0]
        name = self._response_name(job, key)
        # The same prompt can describe two different occurrences. Attribute
        # actual duplicate work to the existing evidence-bound cache identity.
        if workload.ENABLED:
            workload.mark("request_ready", request=key, packet=workload._tag(name))
        start = time.monotonic()
        local = cache / (key + ".json")
        attempts = 0

        def guard():
            nonlocal attempts
            workload.mark("verify_start", attempt=attempts+1)
            if verify:
                verify()
            attempts += 1
            workload.mark("verify_done", attempt=attempts)

        # Even on a hit, recheck the packet digest, response schema, candidate
        # membership, confidence and reference bounds against today's evidence.
        # Guard only that owner's exact request. Each caller still validates
        # its own IDs, including on a hit after waiting for another session.
        with _ACTIVE_LOCK:
            lock = _ACTIVE.setdefault((self.root,key), threading.Lock())
        with lock:
            workload.mark("request_lock_acquired")
            saved = self._get(name)
            if job.task != "vision" and saved is None and (name in self.exhausted or self._get(name+".rejected") == key):
                raise sol.RequestExhausted("invalid-envelope")
            if local.exists() and (saved is None or recall.load(local) != saved):
                # Two equal prompts may describe different occurrences. A
                # prompt-only file cannot prove which observation it reviewed.
                cache = cache / ("bound-"+name[:-5])
                cache.mkdir(mode=0o700,exist_ok=True)
                local = cache / (key+".json")
            hit = "resume" if local.exists() else "new"
            if not local.exists():
                if saved is not None:
                    hit = "shared"
                    with TemporaryDirectory(dir=cache) as temp:
                        path = Path(temp)/"cached"
                        recall.document(path, saved)
                        path.replace(local)
            workload.mark("cache_checked", cache=hit)
            try:
                if hit == "new":
                    workload.mark("slot_wait")
                    with _SLOTS.acquire():
                        if workload.ENABLED:
                            workload.mark("slot_acquired", occupied=_SLOTS.busy, capacity=_SLOTS.limit)
                        try:
                            if job.task == "vision":
                                result = self._read_photo(job, cache, guard, prepared, name)
                                if "failures" in result.get("extraction", {}):
                                    self._record(job, key, result)
                                    return result
                            else:
                                result = sol._read(job, cache, guard, prepared=prepared)
                        except sol.RequestExhausted as exc:
                            if str(exc) == "invalid-envelope":
                                self._put(name+".rejected", key)
                                self.exhausted.add(name)
                            raise
                        finally:
                            workload.mark("slot_releasing")
                else:
                    result = sol._read(job, cache, guard, prepared=prepared)
                if hit == "new" and local.exists():
                    saved = recall.load(local)
                    self._put(name, saved)
                    workload.mark("shared_cache_saved")
                if saved is None or saved["request"] != key or not local.exists() or recall.load(local) != saved:
                    raise sol.AnalysisError("unbound-reader")
                direct_claims.bind(job, result, saved)
                self._record(job, key, result)
                return result
            finally:
                with self.metrics_lock:
                    self.stats[job.task].update({hit:1, "attempts":attempts,
                        "worker_ms":round((time.monotonic()-start)*1000)})

    def _read_photo(self, job, cache, guard, prepared, name):
        key = prepared[0]
        marker = name + ".rejected"
        failure = self._get(marker)
        # Legacy markers contain just the key for the first rejected response.
        reasons = ["previous response rejected (detail unavailable)"] if failure == key else list(failure or [])
        while len(reasons) < 2:
            try:
                return sol._read(job, cache, guard, prepared=prepared)
            except sol.PhotoReplyError as exc:
                reasons.append(str(exc))
                self._put(marker, reasons)
                sol._progress(f"vision {key[:12]} rejected attempt {len(reasons)}: {exc}")
        return dict(observations={c["id"]: "unresolved" for c in job.cards},
                    extraction=dict(request=key, model=job.model, failures=reasons),
                    items=[], missing=len(job.cards), rejected={"invalid-photo-response": 1})

    def _record(self, job, key, result):
        # Counts and fixed validator codes only. The raw reply stays in the
        # authenticated owner cache. Never print model text or source IDs.
        counts = dict(task=job.task, model=job.model, sources=sorted({c["source"] for c in job.cards}),
                      inputs=len(job.cards), accepted=(0 if "failures" in result.get("extraction", {})
                                                       else len(result.get("observations", result["items"]))),
                      missing=result.get("missing", 0), rejected=dict(result.get("rejected", {})))
        with self.metrics_lock:
            self.coverage.append(dict(counts, request=key))
        if counts["missing"] or counts["rejected"]:
            sol._progress("coverage " + _json(counts))

    def observe(self, root, index):
        """Use the literal record unless its content must first be transcribed."""
        scans = recall.scans(root, index)
        images, repeated = {}, {}
        for key, card in index.items():
            if card.get("photo"):
                # Share a visual description only. Each occurrence keeps its own
                # date, provenance, OCR, action and event when sent to Sol.
                digest = (card.get("upload_sha256"), card["image_sha256"])
                if digest in images:
                    repeated[key] = images[digest]["id"]
                else:
                    images[digest] = card
        jobs = []
        for group in sol._chunks(images.values(), limit=20 if sol.MODEL == sol.recall.NOVA_MODEL else 25):
            paths = [root/"vision"/scans[c["id"]]["image"] for c in group]
            jobs.append(visual_job(group, scans, paths))
        notes = {}
        if jobs:
            for result in sol._parallel(self.cache, jobs, self.verify, read=self.read):
                for key, value in result["observations"].items():
                    notes[key] = dict(result["extraction"], observation=value)
        for key, first in repeated.items():
            notes[key] = notes[first]
        if workload.ENABLED and repeated:
            workload._write(self.root.parent, "reused_visual", rows={
                observation_tag(index[k]): observation_tag(index[first]) for k, first in repeated.items()})
        return recall.save_observations(root, index, notes, scans)

    def process(self, root, cache, index, verify, proof):
        self.cache, self.verify = cache, verify
        investigation = None
        start = time.monotonic()
        def mark(phase):
            nonlocal start
            now = time.monotonic()
            self.phases[phase] = round((now-start)*1000)
            start = now
        try:
            if workload.ENABLED:
                _inventory(self.root.parent, index, proof)
            observed = self.observe(root, index)
            mark("observations")
            evidence = recall.investigable(observed)
            if not evidence:
                raise sol.RequestExhausted("no-resolved-observations")
            prior = self.confirmed_swipes({row["source"] for row in evidence.values()}) if self.confirmed_swipes else ()
            job = direct_claims.investigation(list(evidence.values()), confirmed_swipes=prior)
            if self.report_story_phase:
                self.report_story_phase(StoryPhase.UNDERSTANDING)
            result = self.read(job, cache, verify)
            mark("global")
            if self.report_story_phase:
                self.report_story_phase(StoryPhase.CONSOLIDATING)
            investigation = dict(received=len(evidence), unresolved=len(observed)-len(evidence),
                                 findings=len(result["claims"]))
            pool, citations = recall.stage_review(root, observed, result)
            items = dict(zip(pool, result["items"], strict=True))
            count = direct_claims.save(root, pool, citations, items)
            mark("local_binding")
            return count
        finally:
            metrics = dict(phases_ms=self.phases, jobs=dict(self.stats), packets=self.coverage,
                           incomplete="local_binding" not in self.phases, investigation=investigation)
            with TemporaryDirectory(dir=cache) as scratch:
                tmp = Path(scratch)/"metrics"
                recall.document(tmp,metrics)
                tmp.replace(cache/"timing.json")
            totals = sum(self.stats.values(), Counter())
            sol._progress("two-stage results " + _json(dict(phases_ms=self.phases,
                          hits=totals["shared"]+totals["resume"],attempts=totals["attempts"])))
