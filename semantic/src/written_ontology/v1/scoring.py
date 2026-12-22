"""Private evidence ranking. The graph moves support, never answers or citations.

Raw observations, term identity and eligibility have already been checked upstream.
Scores are relative indices, not probabilities or thresholds for issuing cards.
"""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from heapq import heappop, heappush
import json
from math import exp, isfinite, log
from types import MappingProxyType

from ..model_v0.release import WEIGHTS, WEIGHTS_SHA256
from ..model_v0.scoring import _age, _layout, _weight
from . import diagnosticity, extraction, links
from .catalogue import INTERNAL, VERSION
from .claims import Proposition, digest, encode, require_text

POLICY = "written-graph-5"
# Only user-independent starting values. No term lists or user-specific rules.
_LEVEL = {"low": -1, "medium": 0, "high": 1, "unknown": 0}
_CREDIT = {"designer": .55, "manufacturer": .35, "producer": .25,
           "publisher": .25, "distributor": .12, "host": .12}


@dataclass(frozen=True)
class Weights:
    """Sparse log adjustments. A model is tied to its dataset and base release."""
    synthetic: bool
    adjustments: dict = field(default_factory=dict)

    def __post_init__(self):
        if type(self.synthetic) is not bool or any(
            not isinstance(k, str) or type(v) not in (float, int) or not isfinite(v) or abs(v) > .5
            for k, v in self.adjustments.items()
        ):
            raise ValueError("Invalid scoring weights")
        object.__setattr__(self, "adjustments", MappingProxyType(dict(self.adjustments)))

    @property
    def version(self):
        return digest([POLICY, VERSION, WEIGHTS_SHA256, self.synthetic, dict(self.adjustments)])

    def factor(self, features):
        return exp(sum(self.adjustments.get(k, 0) * x for k, x in features.items()))


def _check(store, as_of, weights, eligible_packets):
    if type(as_of) is not date or not isinstance(eligible_packets, (set, frozenset, tuple)):
        raise ValueError("Pass a scoring date and approved packet fingerprints")
    if weights is None:
        return Weights(store.synthetic)
    if not isinstance(weights, Weights) or weights.synthetic != store.synthetic:
        raise ValueError("Mismatched weights")
    return weights


def _edge(fact, weights):
    _, relation, _, role, _, direction = fact["weight_key"]
    forward = direction == "forward"
    prior = .35 if forward else .15
    if relation == "is_a_type_of":
        prior = .8
    elif relation == "credited_to" and forward:
        prior = _CREDIT.get(role, .45)
    elif relation == "is_a_member_of" and forward:
        prior = .5
    elif relation == "appears_in" and forward:
        prior = {"original_soundtrack": .55, "pre_existing_music": .15}.get(role, .8)
    features = {"link:" + digest(fact["weight_key"]): 1,
                f"relation:{direction}:{relation}:{role}": 1}
    # No number of votes may turn a path into an amplifier.
    return dict(fact, weight=min(1., prior * weights.factor(features)), features=features)


def _routes(store, row, targets, blocked, weights, contexts):
    """Best path per destination. Only categorical parents propagate recursively."""
    origin = row["claim"]["term"]
    best = {origin: (1., [])}
    queue = [(-1., origin)]
    while queue:
        negative, node = heappop(queue)
        strength, path = best[node]
        if -negative < strength:
            continue
        for fact in links.neighbors(store.db, node):
            if fact["relation"] != "is_a_type_of" or fact["target"] in blocked:
                continue
            if fact["context"] and fact["weight_key"] not in contexts:
                continue
            edge = _edge(fact, weights)
            n, value = fact["target"], strength * edge["weight"]
            if value > best.get(n, (0,))[0]:
                best[n] = (value, [*path, edge])
                heappush(queue, (-value, n))
    # Factual links can only corroborate independently proposed interests.
    for inverse in (False, True):
        for fact in links.neighbors(store.db, origin, inverse=inverse):
            dest = fact["source"] if inverse else fact["target"]
            if fact["relation"] == "is_a_type_of" or dest in blocked or dest not in targets:
                continue
            if fact["context"] and fact["weight_key"] not in contexts:
                continue
            edge = _edge(fact, weights)
            if edge["weight"] > best.get(dest, (0,))[0]:
                best[dest] = (edge["weight"], [edge])
    return best


def _votes(row, records, as_of, weights):
    """One candidate vote per traceable observation, before episode grouping."""
    scope = row["claim"]["relationship"] + ":" + row["claim"].get("action", "")
    levels = {f"{scope}:dimension:{k}": _LEVEL[v] * (-1 if k == "rival" else 1)
              for k, v in row["dimensions"].items() if _LEVEL[v]}
    quality = exp(.15 * sum(levels.values()))
    if row["confidence"] == "tentative":
        quality *= WEIGHTS["tentative_factor"]
    for record in records:
        source, action = record["source"], record["action"]
        role = row["diagnosticity"]["roles"][record["id"]]
        prior = _weight(record) * diagnosticity.FACTOR[role]
        if prior <= 0:  # Includes cancellations and ineligible editorial playlist actions.
            continue
        action_key = digest([source, action])
        features = {**levels, f"{scope}:basis:{row['basis']}": 1,
                    f"{scope}:action:" + action_key: 1,
                    f"{scope}:target:{row['kind']}:action:" + action_key: 1,
                    f"{scope}:role:{role}": 1}
        age = _age(record["date"], as_of)
        recency = 1.
        if row["claim"]["relationship"] != "experience":
            config = WEIGHTS["recency"]
            if age is None:
                recency = config["unknown"]
            else:
                decay = 2 ** (-age / config["half_life_months"])
                recency = config["floor"] + (1 - config["floor"]) * decay
                features[f"{scope}:freshness"] = 2 * decay - 1
        mass = prior * quality * recency * weights.factor(features)
        yield dict(id=record["id"], event=diagnosticity.decision_id(record), date=record["date"],
                   source=source, family=_layout(source)[1], action=action,
                   prior=prior, recency=recency, basis=row["basis"], receipt=row["receipt"],
                   scope=scope, role=role, features=features, strength=min(1., mass))


def _aggregate(votes, weights):
    """Max per decision across all routes. Repeat credit within a family falls as 1/n²."""
    by_event = {}
    by_source = defaultdict(set)
    for vote in votes:
        by_source[vote["source"]].add(vote["id"])
        event = vote["event"]
        if event not in by_event or vote["strength"] > by_event[event]["strength"]:
            by_event[event] = vote
    unknown = by_event.pop(None, None)
    grouped = sorted(by_event.values(), key=lambda v: (-v["strength"], v["id"]))
    families = Counter()
    winning = []
    for vote in grouped:
        family = vote["family"]
        families[family] += 1
        n = families[family]
        # A single unbounded stream contributes at most a small multiple of its first vote.
        feature = {vote["scope"] + ":repeat": min(1., log(n))} if n > 1 else {}
        mass = vote["strength"] * weights.factor(feature) / n**2
        winning.append(dict(vote, mass=mass, features={**vote["features"], **feature}))
    total = sum(v["mass"] for v in winning)
    # Without a decision ID, evidence can stand alone but never prove repetition.
    if unknown and unknown["strength"] > total:
        total = unknown["strength"]
        winning = [dict(unknown, mass=total)]
    support = 100 * (1 - exp(-total))
    return dict(support=round(support, 4), episodes=len(grouped),
                sources={s: sorted(ids) for s, ids in by_source.items()},
                contributions=winning)


def _score(row, votes, weights, album=False):
    score = _aggregate(votes, weights)
    # A stronger indirect path can win a shared episode without erasing the direct signal.
    direct = sorted({(v["family"], v["action"]) for v in votes if not v["path"]})
    strongest = max((v["strength"] for v in score["contributions"]), default=0.)
    # A ranking proxy, separate from the reviewed confidence and the value of a question.
    importance = .55 * score["support"] + 45 * strongest
    if album:
        importance *= .5
    return dict(score, key=row["key"], receipt=row["receipt"], label=row["label"],
                direct_signals=direct,
                claim=row["claim"], confidence=row["confidence"], answer=row["answer"],
                importance=100. if row.get("favorite") and strongest else round(importance, 4))


def direct_support(records, readings, tag, confidence, as_of):
    """Ordinal evidence support for one reviewed claim, independent of deck priority."""
    roles = diagnosticity.roles_for(records, tag["type"], tag["relationship"], tag["action"],
                                   readings=readings)
    row = dict(claim=tag, dimensions={}, confidence=confidence, diagnosticity={"roles": roles},
               kind=tag["type"], basis=tag["basis"], receipt=None)
    weights = Weights(False)
    return round(_aggregate(_votes(row, records, as_of, weights), weights)["support"])


def _plain_interest(row):
    return row["claim"] == vars(Proposition(row["claim"]["term"], "interest"))


def _blocked(store, owner, *, learning=False):
    # A hidden target is absent from review. Never rediscover it through a child.
    return {r["term"] for r in store.db.execute("""
        SELECT term, proposition, response FROM latest_feedback
        WHERE owner=? AND response IN ('hide','false')
        """, (owner,)) if (r["response"] == "hide" or not learning)
            and Proposition(r["term"], "interest").key(owner) == r["proposition"]}


def rank(store, owner, *, as_of, weights=None, eligible_packets=(), freeze=False, contexts=None,
         graph=True):
    """Rank one authorized snapshot. Real packets require explicit current eligibility.

    Contextual links require an explicit match per origin receipt and direction.
    A derived row has no receipt and is never a training label or an automatic card.
    """
    ranked, _, _ = _score_inventory(store, owner, as_of=as_of, weights=weights,
                                   eligible_packets=eligible_packets, freeze=freeze,
                                   contexts=contexts, graph=graph)
    return sorted(ranked, key=lambda r: (-r["importance"], -r["support"], r["key"]))


def _score_inventory(store, owner, *, as_of, weights, eligible_packets, freeze, contexts, graph,
                    assessments=None):
    """Return scores with the exact review rows and known prerequisites used for this plan."""
    require_text(owner)
    weights = _check(store, as_of, weights, eligible_packets)
    rows = {}
    votes = defaultdict(list)
    blocked = _blocked(store, owner)
    inventory, citations, known = store._inventory(owner, include_internal=True)
    for key, row in inventory.items():
        if not store.synthetic and row["packet"] not in eligible_packets:
            if _plain_interest(row):
                blocked.add(row["claim"]["term"])
            continue
        require_text(row["receipt"])
        row = row.copy()  # Keep scoring annotations out of the public review.
        rows[key] = row
        records = citations[key]
        # A frozen schedule can reuse the pooled judgment for this exact revision.
        assessment = assessments.get(row["receipt"]) if assessments is not None else None
        scope = row.get("scope", "standalone")
        if assessment is None:
            assessment = diagnosticity.evaluate(
                records, row["kind"], row["claim"]["relationship"], row["claim"]["action"],
                readings=row.get("readings"), dimensions=row["dimensions"],
                scope=scope, survives=row.get("survives"))
        elif (assessment["roles"] != row.get("readings") or assessment["scope"] != scope
              or assessment["verdict"] != diagnosticity.verdict(assessment["roles"], scope)):
            raise ValueError("Assessment does not match the current evidence or policy")
        row["diagnosticity"] = assessment
        if "scope" in row and _plain_interest(row):
            blocked.add(row["claim"]["term"])
        if row["answer"] != "false" and "scope" not in row:
            votes[key] = [dict(v, path=[]) for v in _votes(row, records, as_of, weights)]

    origins = {r["claim"]["term"]: (r, tuple(votes[k])) for k, r in rows.items()
               if graph and _plain_interest(r) and votes[k]}
    for origin, (row, direct) in sorted(origins.items()):
        matched = (contexts or {}).get(row["receipt"], ())
        routes = _routes(store, row, origins, blocked, weights, matched)
        for term, (strength, path) in routes.items():
            if origin == term:
                continue
            claim = Proposition(term, "interest")
            key = claim.key(owner)
            if key not in rows:
                rows[key] = dict(key=key, label=store.term(term)["label"], claim=vars(claim),
                                 answer=None, receipt=None, confidence="tentative")
            for vote in direct:
                votes[key].append(dict(vote, path=path, strength=vote["strength"] * strength))

    results = []
    version = weights.version
    for key, row in rows.items():
        album = "Album" in store.term(row["claim"]["term"])["metadata"]["subtypes"]
        score = _score(row, votes[key], weights, album)
        results.append(dict(score, policy=POLICY, graph=graph, weights=version,
                            diagnosticity=row.get("diagnosticity"), as_of=as_of.isoformat()))
    if freeze:
        _freeze(store, owner, results)
    return results, inventory, known


def preview(store, packet, panel, *, as_of, weights=None, eligible_packets=()):
    """Score every retained Stage 2 proposal directly, even before identity review.

    A name, parent suggestion or alias match is never permission to traverse a link.
    """
    weights = _check(store, as_of, weights, eligible_packets)
    if not store.synthetic and packet.fingerprint not in eligible_packets:
        return {}
    result = {}
    version = weights.version
    for key, item in extraction.resolve(store, packet, panel).items():
        claim = item["claim"]
        hint = item.get("annotation") if item["status"] == "proposed" else None
        kind, action = (hint["type"], hint["action"]) if hint else ("unknown", "")
        row = dict(claim=dict(relationship=claim["kind"], action=action), kind=kind,
                   receipt=None, dimensions={},
                   confidence=claim["confidence"], basis="inferred")
        evidence = list(map(asdict, packet.cited(claim["ids"])))
        row["diagnosticity"] = diagnosticity.evaluate(evidence, kind, claim["kind"], action)
        votes = [dict(v, path=[]) for v in _votes(row, evidence, as_of, weights)]
        result[key] = dict(item, **_aggregate(votes, weights), policy=POLICY,
                           diagnosticity=row["diagnosticity"], weights=version, as_of=as_of.isoformat())
    return result


def _freeze(store, owner, results):
    with store.db:
        for result in results:
            receipt = result["receipt"]
            if (not receipt or result["claim"]["relationship"] in INTERNAL
                    or result["answer"] is not None or not result["contributions"]
                    or store.db.execute("SELECT 1 FROM feedback WHERE owner=? AND receipt=?",
                                        (owner, receipt)).fetchone()):
                continue
            snapshot = encode(result)
            store.db.execute("INSERT OR IGNORE INTO score_traces VALUES(?,?)", (receipt, snapshot))
            if store.db.execute("SELECT snapshot FROM score_traces WHERE receipt=?",
                                (receipt,)).fetchone()[0] != snapshot:
                raise ValueError("A changed prediction needs a new receipt policy")


def prediction(store, owner, receipt):
    """Inspect the originally scored paths even after the graph or the weights change."""
    require_text(owner, receipt)
    row = store.db.execute("""
        SELECT s.snapshot FROM score_traces s JOIN claims c USING(receipt)
        WHERE c.owner=? AND s.receipt=?""", (owner, receipt)).fetchone()
    return json.loads(row[0]) if row else None


def _credit(trace):
    # One label has one budget. Repetition, alternate paths and long chains
    # cannot turn a person's swipe into many independent examples.
    shares = defaultdict(float)
    for vote in trace["contributions"]:
        factors = [vote["features"], *(e["features"] for e in vote["path"])]
        for group in factors:
            for k, x in group.items():
                shares[k] += vote["mass"] * x
    total = sum(map(abs, shares.values()))
    return {k: v / total for k, v in shares.items() if v}


def fit(store, grants):
    """Refit from current explicit answers. Return candidate weights, never deploy them.

    Grants map owner to the exact packet fingerprints currently eligible for
    training. Do not substitute eligibility for private inference.
    """
    balance, exposure = Counter(), Counter()
    for owner, packets in sorted(grants.items()):
        # Old answered revisions are intentional. Recheck each contributing receipt
        # against current visibility and grants without rebuilding historical features.
        hidden = _blocked(store, owner, learning=True)
        approved = {row["receipt"] for row in store.db.execute("""
            SELECT receipt, snapshot FROM claims c WHERE owner=? AND NOT EXISTS (
                SELECT 1 FROM latest_feedback f WHERE f.owner=c.owner
                AND f.proposition=c.proposition AND f.response='hide')
            """, (owner,)) if store.synthetic or json.loads(row["snapshot"])["packet"] in packets}
        for example in store.examples(owner, eligible_packets=packets):
            if example["truth"] is None:
                continue
            trace = prediction(store, owner, example["receipt"])
            if not trace or trace["policy"] != POLICY:
                continue
            review = trace.get("diagnosticity")
            if review and review["method"] == "contextual" and review["verdict"] == "insufficient":
                continue  # An answer can confirm a fact without validating the inference.
            if any(
                c["receipt"] not in approved or any(
                    e["source"] in hidden or e["target"] in hidden for e in c["path"]
                ) for c in trace["contributions"]
            ):
                continue
            for key, share in _credit(trace).items():
                balance[key] += share if example["truth"] else -share
                exposure[key] += abs(share)
    # Shrink low-data corrections towards the hand-set starting values. No
    # hard admission threshold and no accumulated drift on retries or refits.
    return Weights(store.synthetic, {k: .5 * value / (4 + exposure[k])
                                     for k, value in balance.items() if value})
