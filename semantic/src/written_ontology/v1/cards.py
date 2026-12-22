"""One private verification session, using only reviewed claims and questions."""

from collections import Counter, defaultdict
import json

from . import links, scoring
from .catalogue import INTERNAL, card_identity_supported
from .claims import Proposition, digest, encode, require_text

POLICY = "written-cards-15"


def check_detail(store, owner, receipt, child, cited):
    """A reviewer binds a specific detail. A roster or a category edge never suffices."""
    parent = store.inspect(owner, receipt)
    a, b = parent["claim"], child["claim"]
    if (child["question"] or "detail_of" in parent or "selection" in parent
            or a["term"] == b["term"] or any(p["qualifier"] or p["status"] != "unknown"
                                            for p in (a, b))):
        raise ValueError("Expected a review-only detail and a direct parent")
    sub = set(store.term(a["term"])["metadata"]["subtypes"])
    detail = set(store.term(b["term"])["metadata"]["subtypes"])
    if a["action"] == b["action"] == "visited" and "City" in sub:
        shared = {r.event for r in cited if r.event} & {r["event"] for r in parent["evidence"]}
        if shared and detail & {"Attraction", "Establishment"}:
            return
    if a["relationship"] == b["relationship"] == "interest" and (
        ("Cuisine" in sub and "Food" in detail)
        or ("Musical group" in sub and child["kind"] == "person")
        or ("Discipline" in sub and child["kind"] == "concept")
    ):
        return
    raise ValueError("Unsupported detail link or different trips")


def _gates(store, owner, row, known):
    """Each group is an OR. Distinct prerequisites must all hold."""
    groups = [set(row["requires"])] if row["requires"] else []
    claim = row["claim"]
    if claim["relationship"] != "interest" or claim["qualifier"] or claim["status"] != "unknown":
        return groups
    term = claim["term"]
    if row["kind"] == "concept":
        parents = set()
        for fact in links.neighbors(store.db, term):
            if fact["context"]:
                continue
            key = Proposition(fact["target"], "interest").key(owner)
            if key not in known:
                continue
            if fact["relation"] == "is_a_type_of":
                parents.add(key)
        if parents:
            groups.append(parents)
    return groups


def _unlock(gates, *, answers=None):
    """Visit each enabled card once. Missing parents and unseeded cycles stay closed.

    For a live answer chain any Yes in a group opens that gate. For scheduling,
    each referenced parent gets its own gate so every reference precedes its child.
    """
    waiting = defaultdict(list)
    needed = {}
    for child, groups in gates.items():
        needed[child] = set(range(len(groups)))
        for i, group in enumerate(groups):
            for parent in group:
                waiting[parent].append((child, i))
    ready = [k for k in gates if not needed[k]]
    position = {k: i for i, k in enumerate(gates)}
    wave = Counter()
    for parent in ready:
        if answers is not None and answers[parent]["answer"] != "true":
            continue
        for child, i in waiting.get(parent, ()):
            if i not in needed[child]:
                continue
            needed[child].remove(i)
            # Preserve the original ranked scan order without rescanning blocked rows.
            wave[child] = max(wave[child], wave[parent] + (position[parent] > position[child]))
            if not needed[child]:
                ready.append(child)
    if answers is not None:
        return set(ready)
    return sorted(ready, key=lambda k: (wave[k], position[k]))


def _pattern(row, metadata, score, gates):
    """Sample comparable checks. An answer never becomes a label on another claim."""
    claim = row["claim"]
    domains = metadata["domains"]
    # Preserve distinct experiences and diagnostic subjects. Only sample within
    # the same prerequisite set, e.g. several artists of a confirmed genre.
    if (not domains or claim["relationship"] != "interest" or claim["qualifier"]
            or row["dimensions"]["specificity"] == "high"):
        return row["key"]
    return digest([row["kind"], domains, metadata["subtypes"], metadata["roles"],
                   claim["status"], row["basis"], row["confidence"], score["direct_signals"],
                   len(row["episodes"]) > 1, [sorted(group) for group in gates]])


def _question_subject(row, metadata):
    claim = row["claim"]
    if row["kind"] == "character" or claim["relationship"] not in ("interest", "experience", "pet_ownership"):
        return False
    if not card_identity_supported(row["kind"], metadata["domains"], roles=metadata["roles"],
                                   subtypes=metadata["subtypes"]):
        return False
    # Musical genres describe the listening history. Keep the scored term and
    # its classification edges for private review without scheduling a swipe.
    if row["kind"] == "concept" and "Genre" in metadata["subtypes"] and "Music" in metadata["domains"]:
        return False
    return row["kind"] != "work" or (claim["action"] != "listened_to" and
                                     not {"Album", "Musical composition"}.intersection(metadata["subtypes"]))


def _reason(row, score, metadata, gates, enabled):
    if row["answer"] is not None:
        return "answered"
    if row.get("detail_of"):
        return "detail"
    if not row["question"] or not row["value"]:
        return "review_only"
    if not score["direct_signals"]:
        return "no_direct_support"
    if not _question_subject(row, metadata):
        return "review_only"
    # Reviewed specialties already passed the per-modifier checks. A legacy
    # action-only record cannot supply those judgments via its confidence.
    if row["kind"] == "concept" and gates and "readings" not in row:
        return "broad_only"
    if not enabled:
        return "waiting"
    return "ready"


class Deck:
    """Ask each eligible proposition. Representative sampling is an opt-in experiment."""

    def __init__(self, store, owner, *, as_of, weights=None, eligible_packets=(), contexts=None,
                 graph=True, sample=False, assessments=None):
        require_text(owner)
        self.store, self.owner, self.as_of = store, owner, as_of
        self.weights, self.eligible_packets, self.contexts = weights, eligible_packets, contexts
        self.graph, self.sample = graph, sample
        # In-process direct judgments keyed by the immutable store.record() receipt.
        self._assessments = assessments
        self.closed = False
        self._current = None
        self._skipped = {}

    def _plan(self, *, schedule=False, comparisons=(), proposal_order=None):
        store, owner = self.store, self.owner
        assessed, inventory, known = scoring._score_inventory(
            store, owner, as_of=self.as_of, weights=self.weights, eligible_packets=self.eligible_packets,
            contexts=self.contexts, graph=self.graph, freeze=schedule,
            assessments=self._assessments if schedule else None)
        scores = {s["key"]: s for s in assessed if s["receipt"]}
        rows = {k: r for k, r in inventory.items()
                if k in scores and r["claim"]["relationship"] not in INTERNAL}
        meta = {k: store.term(r["claim"]["term"])["metadata"] for k, r in rows.items()}
        # The live review has already approved the question and bound
        # its prerequisites. Scheduling only orders those approved rows.
        # Unreviewed catalogue records still need a local eligibility check.
        reviewed = {k for k, r in rows.items() if schedule and self._assessments
                    and r["receipt"] in self._assessments and r["question"]
                    and _question_subject(r, meta[k])
                    and scores[k]["diagnosticity"]["verdict"] == "ask"}
        gates = {k: ([set(r["requires"])] if r["requires"] else []) if k in reviewed
                 else _gates(store, owner, r, known) for k, r in rows.items()}
        # A new schedule has no answers. Its only open questions are roots.
        reachable = {k for k in gates if not gates[k]} if schedule else _unlock(gates, answers=rows)
        yes = {k for k in reachable if rows[k]["answer"] == "true"}
        confirmed = {rows[k]["receipt"] for k in yes}
        # Only explicitly sampled revisions are deferred. New evidence gets a fresh review.
        represented = set()
        responses = {}
        for label in store.db.execute("SELECT * FROM labels WHERE owner=?", (owner,)):
            previous = json.loads(label["snapshot"])
            if not store.synthetic and previous["packet"] not in self.eligible_packets:
                continue
            responses[label["proposition"]] = label["receipt"]
            if self.sample and label["proposition"] in reachable and label["response"] in ("true", "false"):
                represented.update(previous.get("selection", {}).get("represented", []))
        patterns = defaultdict(list)
        unlocks = Counter()
        for k, row in rows.items():
            row.pop("receipts")
            row.pop("history_ids")
            row["response_receipt"] = responses.get(k)
            if k in reviewed:
                reason = "ready" if k in reachable else "waiting"
            else:
                reason = _reason(row, scores[k], meta[k], gates[k], k in reachable)
            if schedule and reason == "broad_only" and k in comparisons:
                # A deliberate broad/specialty comparison still needs direct
                # support, a reviewed question and a selected parent.
                row["comparison_only"] = True
                reason = "waiting"
            if schedule and reason == "waiting":
                # Only one OR gate fits on the wire. A matching factual
                # prerequisite is the same gate and counts as one unlock.
                required = set(row["requires"])
                if any(group != required for group in gates[k]):
                    reason = "unbound_gate"
                else:
                    gates[k] = [required]
            if reason == "detail" and row["detail_of"] in confirmed:
                reason = "linked_tentative"
            if self.sample and reason == "ready" and row["receipt"] in represented:
                reason = "sampled_elsewhere"
            if reason == "ready" and any(k == skipped for skipped, _ in self._skipped.values()):
                reason = "skipped"
            if reason == "waiting":
                for group in gates[k]:
                    if not group & yes:
                        unlocks.update(group)
            if reason == "detail":
                unlocks.update([row["detail_of"]])
            row.update(decision=reason, ask=False)

        for k, row in rows.items():
            if row["decision"] == "ready" or (schedule and row["decision"] == "waiting"):
                group = k
                if self.sample and not (unlocks[k] or unlocks[row["receipt"]]):
                    group = _pattern(row, meta[k], scores[k], gates[k])
                patterns[group].append(k)

        def unlock_count(k):
            return unlocks[k] + unlocks[rows[k]["receipt"]]

        def study_order(k):
            # Standalone graph studies have no global investigation.
            return (-unlock_count(k), -scores[k]["importance"], k)

        options = {}
        for group in patterns.values():
            chosen = group[0]
            if len(group) > 1:
                chosen = (self._current[0] if self._current and self._current[0] in group
                          else min(group, key=study_order))
            for k in group:
                if k != chosen:
                    rows[k]["decision"] = "alternative"
            rows[chosen]["ask"] = rows[chosen]["decision"] == "ready"
            options[chosen] = dict(policy=POLICY, origin=rows[chosen]["receipt"],
                score=digest(scores[chosen]), unlocks=unlock_count(chosen),
                prerequisites=sorted({rows[p]["receipt"] for g in gates[chosen] for p in g & yes}),
                represented=sorted(rows[k]["receipt"] for k in group if k != chosen))
        if proposal_order is None:
            proposal_order = sorted(options, key=study_order)
        elif not options.keys() <= proposal_order.keys():
            raise ValueError("Selected question outside investigation")
        return rows, scores, {k: options[k] for k in proposal_order if k in options}

    def schedule(self, *, comparisons=(), after=None, proposal_order=None):
        """Freeze and sample a fresh, unanswered inventory for conditional delivery.

        Return review rows, scores and ordered selections. A conditional row
        remains unaskable until the delivery service checks an actual answer.
        All referenced questions must precede it, including any skip conditions.
        This creates neither a presentation nor a feedback event.
        """
        if self._current or self._skipped or self.closed or self.store.db.execute(
                "SELECT 1 FROM feedback WHERE owner=? LIMIT 1", (self.owner,)).fetchone():
            raise ValueError("Scheduling requires an unanswered inventory")
        rows, scores, options = self._plan(schedule=True, comparisons=comparisons,
                                           proposal_order=proposal_order)
        gates = {k: [(p,) for p in (*rows[k]["requires"], *(after or {}).get(k, ()))]
                 for k in options}
        ordered = {k: options[k] for k in _unlock(gates)}
        for k in options:
            if k not in ordered:
                rows[k].update(decision="unavailable_prerequisite", ask=False)
            elif rows[k]["decision"] == "waiting":
                rows[k]["decision"] = "conditional"
        return rows, scores, ordered

    def review(self):
        """Full current permitted inventory, including reasons for withholding cards."""
        rows, _, _ = self._plan()
        return list(rows.values())

    def next_card(self):
        if self.closed:
            return None
        rows, scores, options = self._plan()
        if not options:
            self.closed = True
            self._current = None
            return None
        key = self._current[0] if self._current and self._current[0] in options else next(iter(options))
        row = rows[key]
        receipt = self._present(row, scores[key], options[key])
        self._current = (key, receipt, options[key])
        return {"id": receipt, "question": row["question"]}

    def _present(self, row, score, selection):
        """Bind the question to exactly one immutable pre-answer prediction."""
        db = self.store.db
        snapshot = json.loads(db.execute("SELECT snapshot FROM claims WHERE owner=? AND receipt=?",
                                        (self.owner, row["receipt"])).fetchone()[0])
        snapshot["selection"] = selection
        receipt = digest([row["key"], snapshot])
        with db:
            db.execute("""INSERT OR IGNORE INTO claims
                (receipt,owner,proposition,term,relationship,snapshot) VALUES(?,?,?,?,?,?)""",
                (receipt, self.owner, row["key"], row["claim"]["term"],
                 row["claim"]["relationship"], encode(snapshot)))
            db.execute("INSERT OR IGNORE INTO score_traces VALUES(?,?)", (receipt, encode(score)))
        return receipt

    def respond(self, receipt, response, *, event_id):
        """Skip lasts for this opening. Neutral retires the question without a truth label."""
        require_text(receipt, event_id)
        if response not in ("true", "false", "neutral", "skip"):
            raise ValueError("Invalid swipe")
        if event_id in self._skipped:
            if response != "skip" or self._skipped[event_id][1] != receipt:
                raise ValueError("Conflicting retry")
            return
        retry = self.store.db.execute("SELECT receipt,response FROM feedback WHERE owner=? AND event_id=?",
                                      (self.owner, event_id)).fetchone()
        if retry:
            if tuple(retry) != (receipt, response):
                raise ValueError("Conflicting retry")
            return
        if not self._current or receipt != self._current[1]:
            raise ValueError("Card is not current")
        key, _, selection = self._current
        _, _, options = self._plan()
        if key not in options or any(options[key][k] != selection[k]
                                     for k in ("origin", "score", "prerequisites")):
            raise ValueError("Stale card")
        if response == "skip":
            self._skipped[event_id] = (key, receipt)
        else:
            self.store.respond(self.owner, receipt, response, event_id=event_id)
        self._current = None
        self.closed = not self._plan()[2]
