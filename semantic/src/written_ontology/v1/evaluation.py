"""Paired, offline evaluation of frozen Written drafts. No reader or training calls."""

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
import json

from . import cards, scoring
from .catalogue import VERSION
from .claims import Packet, Proposition, alias_key, digest, require_text
from .store import Store

PROTOCOL = "written-paired-2"
BUDGETS = (0, 5, 10)
KINDS = ("interest", "experience")
RESPONSES = ("true", "false", "neutral", "skip")


@dataclass(frozen=True)
class Fact:
    """Independent judgment and IDs of known clues. Omit unjudged propositions."""
    truth: bool
    clues: tuple[str, ...] = ()


@dataclass(frozen=True)
class Review:
    """Independent review of the exact evidence. No participant answer is implied."""
    ids: tuple[str, ...]
    allowed: tuple[str, ...] = ()
    relevant: bool | None = None
    worth_asking: bool | None = None

    def __post_init__(self):
        if (not self.ids or len(set(self.ids)) != len(self.ids)
                or set(self.allowed) - {"infer", "ask", "internal", "exclude"}
                or any(x is not None and type(x) is not bool for x in (self.relevant, self.worth_asking))):
            raise ValueError("Invalid evidence review")


def _key(owner, prop):
    if isinstance(prop, Proposition):
        return prop.key(owner)
    if isinstance(prop, str) and len(prop) == 64 and all(c in "0123456789abcdef" for c in prop):
        return prop
    raise ValueError("Use a proposition or its frozen key")


def _keyed(owner, items):
    result = {_key(owner, k): v for k, v in items.items()}
    if len(result) != len(items):
        raise ValueError("Duplicate proposition")
    return result


def _inventory(store, packets, approved):
    """Bind the complete common evidence pool, including uncited observations."""
    if not packets or not all(isinstance(p, Packet) for p in packets):
        raise ValueError("Supply all permitted packets, including unused evidence")
    owner = packets[0].owner
    records, inputs = {}, {}
    for p in packets:
        if p.owner != owner or store.synthetic != p.synthetic or (
            not p.synthetic and p.fingerprint not in approved
        ):
            raise ValueError("Mixed or ineligible evidence")
        inputs[p.fingerprint] = p
        for r in p.records:
            if records.setdefault(r.id, r) != r:
                raise ValueError("Conflicting evidence ID")
    if store.db.execute("SELECT 1 FROM feedback LIMIT 1").fetchone():
        raise ValueError("Start each replay from a pre-feedback store")
    for c in store.db.execute("SELECT owner, receipt, snapshot FROM claims"):
        row = json.loads(c["snapshot"])
        packet = inputs.get(row["packet"])
        if c["owner"] != owner or "selection" in row or not packet:
            raise ValueError("Expected one untouched draft with its original packets")
        evidence = store.inspect(owner, c["receipt"])["evidence"]
        if (row["model"] != packet.model or
                evidence != [asdict(r) for r in packet.cited(row["ids"])]):
            raise ValueError("Draft differs from its cited model input")
    return owner, records


def blind_review(store, packets, *, as_of, eligible_packets=()):
    """Freeze one direct-evidence judgment per proposition before an outside review.

    Return separate artifacts. Only the first goes to the reviewer. Never send
    confidence, rationale, predictions, phone responses or support-based ordering.
    """
    owner, _ = _inventory(store, packets, eligible_packets)
    cases, predictions = [], {}
    scores = scoring.rank(store, owner, graph=False, as_of=as_of,
                          eligible_packets=eligible_packets)
    for score in sorted(scores, key=lambda r: r["key"]):
        row = store.inspect(owner, score["receipt"])
        case = dict(id=row["key"], term=row["label"], kind=row["kind"],
                    relationship=row["claim"]["relationship"], action=row["claim"]["action"],
                    evidence=row["evidence"])
        cases.append(case)
        predictions[case["id"]] = dict(score["diagnosticity"], score=digest(score),
                                       receipt=score["receipt"], weights=score["weights"])
    seal = dict(policy=scoring.POLICY, as_of=as_of.isoformat(),
                cases_sha256=digest(cases), predictions=predictions)
    return cases, dict(seal, sha256=digest(seal))


def _play(rows, order, script):
    """Read the frozen worker order once. Only a reachable Yes opens a branch."""
    if len(set(order)) != len(order) or not set(order) <= rows.keys():
        raise ValueError("Invalid schedule")
    asserted = {k: "inferred" for k, r in rows.items() if r["route"] == "infer"}
    status = {k: r["decision"] for k, r in rows.items()}
    states = [(asserted.copy(), status.copy())]
    questions, seen, yes = [], set(), set()
    for key in order:
        r = rows[key]
        parents, skip = set(r.get("requires", ())), set(r.get("skip_if_yes", ()))
        if not (parents | skip) <= seen:
            raise ValueError("A gate must name earlier questions")
        seen.add(key)
        if (parents and parents.isdisjoint(yes)) or skip & yes:
            continue
        answer = script.get(key)
        questions.append(dict(key=key, card=r["card"], wording=digest(alias_key(r["question"])),
                              response=answer))
        status[key] = "answered" if answer in ("true", "false", "neutral") else "skipped"
        if answer == "true":
            yes.add(key)
            asserted[key] = "explicit"
            # Only historical snapshots can supply an explicit verification link.
            for child in r.get("verified", ()):
                if status[child] != "answered":
                    asserted.setdefault(child, "inherited")
            for child in r.get("tentative", ()):
                if status[child] != "answered":
                    status[child] = "linked_tentative"
        elif answer == "false":
            asserted.pop(key, None)
        states.append((asserted.copy(), status.copy()))
        if len(questions) == max(BUDGETS):
            break
    return questions, states


def _audit(owner, records, rows, reference, reviews, discovered):
    facts = _keyed(owner, reference)
    kinds = {_key(owner, p): p.relationship for p in reference if isinstance(p, Proposition)}
    reviews = _keyed(owner, reviews)
    for review in reviews.values():
        if not isinstance(review, Review) or not set(review.ids) <= records.keys():
            raise ValueError("Review outside the permitted evidence")
    inventory = {}
    for k in sorted(rows.keys() | facts.keys() | reviews.keys() | (discovered or set())):
        row = rows.get(k, {})
        kind = row.get("kind", kinds.get(k))
        fact = facts.get(k)
        if k in facts and ((kind is not None and kind not in KINDS)
                or not isinstance(fact, Fact) or type(fact.truth) is not bool
                or not isinstance(fact.clues, tuple) or len(set(fact.clues)) != len(fact.clues)
                or not set(fact.clues) <= records.keys()):
            raise ValueError("Expected an independent fact and unique in-scope evidence IDs")
        ids = sorted(row.get("ids", ()))
        if row and (not ids or len(set(ids)) != len(ids) or not set(ids) <= records.keys()):
            raise ValueError("Invalid direct citations")
        truth, clues = (fact.truth, fact.clues) if fact else (None, ())
        events = {records[i].event for i in clues}
        review = reviews.get(k)
        match = review is not None and sorted(review.ids) == ids
        route = row.get("route")
        inventory[k] = dict(
            kind=kind, truth=truth, eligible=bool(truth and clues),
            one_event=len(events) == 1 and None not in events,
            discovered=None if discovered is None else k in discovered,
            receipt=row.get("receipt"), rank=row.get("rank"), route=route, ids=ids,
            grounded=bool(set(ids).intersection(clues)), shown_rank=None,
            defensible=route in review.allowed if match and review.allowed and route else None,
            relevant=review.relevant if match else None,
            meaningful=bool(review and review.relevant),
            worth_asking=review.worth_asking if match else None,
            review_mismatch=bool(row and review and not match))
    return inventory


def _metrics(audit, asserted):
    positive = {k for k, a in audit.items() if a["eligible"]}
    correct = {k for k, a in audit.items() if k in asserted and a["truth"] is True}
    wrong = {k for k, a in audit.items() if k in asserted and a["truth"] is False}
    hits = {k for k in correct if audit[k]["grounded"]}
    sparse = {k for k in positive if audit[k]["one_event"]}
    unjudged = (asserted.keys() & audit.keys()) - correct - wrong
    meaningful = {k for k in positive if audit[k]["meaningful"]}
    supported = {k for k in hits if audit[k]["defensible"] is True}
    return dict(correct=len(correct), wrong=len(wrong), unjudged=len(unjudged),
                meaningful=len(meaningful), meaningful_recovered=len(meaningful & supported),
                defensible_recovered=len(supported),
                eligible=len(positive), recovered=len(hits), missed=len(positive - hits),
                one_event=len(sparse), one_event_missed=len(sparse - hits),
                citation_gaps=len((positive & correct) - hits),
                outside_coverage=sum(a["truth"] is True and not a["eligible"] for a in audit.values()))


def _checkpoint(audit, questions, states, budget):
    seen = questions[:budget]
    asserted, status = states[len(seen)]
    decisions = {k: status.get(k, "not_in_draft" if item["discovered"] else
                                "undiscovered" if item["discovered"] is False else "absent")
                 for k, item in audit.items()}
    replies = Counter(q["response"] for q in seen)
    corrected = {q["key"] for q in seen if q["response"] == "false" and q["key"] in states[0][0]
                 and audit[q["key"]]["truth"] is False}
    repeats = sum(1 for i, q in enumerate(seen) if any(
        p["key"] == q["key"] or p["wording"] == q["wording"] for p in seen[:i]))
    origins = {}
    for k, origin in asserted.items():
        counts = origins.setdefault(origin, dict(count=0, correct=0, wrong=0))
        counts["count"] += 1
        counts["correct"] += audit[k]["truth"] is True
        counts["wrong"] += audit[k]["truth"] is False
    asked = {q["key"] for q in seen}
    checked = {k for k, a in audit.items() if a["route"] == "infer"} | asked
    valid = Counter(audit[k]["defensible"] for k in checked)
    relevant = Counter(audit[k]["relevant"] for k in checked)
    value = Counter(audit[k]["worth_asking"] for k in asked)
    return dict(budget=budget, shown=len(seen),
                defensible=valid[True], unjustified=valid[False], unreviewed=valid[None],
                useful_questions=value[True], unnecessary_questions=value[False],
                unreviewed_questions=value[None], irrelevant=relevant[False], relevance_unknown=relevant[None],
                skips=replies["skip"], neutral=replies["neutral"],
                missing_responses=replies[None], repeated_questions=repeats,
                corrected=len(corrected), by_origin=origins,
                by_kind={kind: _metrics({k: a for k, a in audit.items() if a["kind"] == kind}, asserted)
                         for kind in KINDS},
                **_metrics(audit, asserted), asserted=asserted, decisions=decisions)


def evaluate(store, packets, *, version, as_of, reference, responses, eligible_packets=(),
             split="development", discovered=None, graph=True, sample=False, weights=None, contexts=None,
             inferred=(), reviews=None):
    """Schedule a Store fixture once. Only explicitly supplied draft assertions count."""
    require_text(version)
    if type(graph) is not bool or type(sample) is not bool or store.db.in_transaction:
        raise ValueError("Expected a committed snapshot and explicit evaluation settings")
    packets = tuple(packets)
    weights = scoring._check(store, as_of, weights, eligible_packets)
    with Store(synthetic=store.synthetic, threshold=store.threshold) as copy:
        store.db.backup(copy.db)
        owner, records = _inventory(copy, packets, eligible_packets)
        source, scores, selected = cards.Deck(
            copy, owner, as_of=as_of, weights=weights, graph=graph,
            sample=sample, contexts=contexts, eligible_packets=eligible_packets).schedule()
    inferred = {_key(owner, p) for p in inferred}
    if not inferred <= source.keys():
        raise ValueError("Unknown draft assertion")
    rows, receipts = {}, {}
    for rank, k in enumerate((k for k in scores if k in source), 1):
        r = source[k]
        route = "infer" if k in inferred else "ask" if k in selected else "internal"
        rows[k] = dict(kind=r["claim"]["relationship"], receipt=r["receipt"], rank=rank,
                       decision=r["decision"], route=route, ids=r["ids"], requires=r["requires"],
                       question=r["question"], card=r["receipt"])
        receipts[r["receipt"]] = k
    for k, r in source.items():
        if r.get("detail_of") in receipts:
            # A confirmed parent provides context only, even for a well-supported detail.
            rows[receipts[r["detail_of"]]].setdefault("tentative", []).append(k)
    config = dict(version=version, ontology=VERSION, scoring=scoring.POLICY,
                  selection=cards.POLICY, weights=weights.version, graph=graph, sample=sample,
                  models=sorted({p.model for p in packets}),
                  packets=digest(sorted({p.fingerprint for p in packets})))
    return grade(owner, records, rows, list(selected), config=config, synthetic=store.synthetic,
                 as_of=as_of, reference=reference, responses=responses, split=split,
                 discovered=discovered, reviews=reviews)


def grade(owner, records, rows, order, *, config, synthetic, as_of, reference, responses,
          reviews=None, discovered=None, split="development"):
    """Grade checked, pre-answer decisions. The answer key cannot change the schedule."""
    require_text(owner, config["version"])
    if type(as_of) is not date or split not in ("development", "held_out"):
        raise ValueError("Invalid date or split")
    script = _keyed(owner, responses)
    if any(answer not in RESPONSES for answer in script.values()):
        raise ValueError("Invalid independent response script")
    questions, states = _play(rows, order, script)
    found = None if discovered is None else {_key(owner, p) for p in discovered}
    audit = _audit(owner, records, rows, reference, reviews or {}, found)
    for pos, q in enumerate(questions, 1):
        if q["key"] in audit and audit[q["key"]]["shown_rank"] is None:
            audit[q["key"]]["shown_rank"] = pos
    checkpoints = [_checkpoint(audit, questions, states, n) for n in BUDGETS]
    # Compact per-question transitions preserve when quality changed between checkpoints.
    changes = []
    previous = set()
    for asserted, _ in states:
        changes.append(dict(added=sorted(asserted.keys() - previous),
                            removed=sorted(previous - asserted.keys())))
        previous = set(asserted)
    case = dict(protocol=PROTOCOL, owner=digest(owner), synthetic=synthetic,
                split=split, as_of=as_of.isoformat(), responses=digest(script),
                reference=digest({_key(owner, k): asdict(v) for k, v in reference.items()}),
                reviews=digest({_key(owner, k): asdict(v) for k, v in (reviews or {}).items()}),
                evidence=digest({k: asdict(r) for k, r in records.items()}))
    # A private worker snapshot may also contain image and metadata hashes.
    if "input_sha256" in config:
        case["input_sha256"] = config["input_sha256"]
    config = dict(config, candidates=digest({k: [r["kind"], sorted(r["ids"])] for k, r in rows.items()}))
    report = dict(case=case, config=config, audit=audit, questions=questions, changes=changes, checkpoints=checkpoints)
    return dict(report, sha256=digest(report))


def _outcomes(run, asserted):
    facts = run["audit"]
    hits = {k for k in asserted if facts[k]["eligible"] and facts[k]["grounded"]}
    errors = {k for k in asserted if facts[k]["truth"] is False}
    unknown = {k for k in asserted if facts[k]["truth"] is None}
    unsupported = set(asserted) - hits - errors - unknown
    return hits, errors, unknown, unsupported


def _cost(run, target):
    """First observed cost that sustains baseline final quality to the end of this replay."""
    required, allowed_errors, unknown, unsupported = target
    if not required or any(q["response"] is None for q in run["questions"]):
        return None
    current, earliest = set(), None
    for i, step in enumerate(run["changes"]):
        current.difference_update(step["removed"])
        current.update(step["added"])
        hits, errors, unjudged, gaps = _outcomes(run, current)
        if required <= hits and errors <= allowed_errors and unjudged == unknown and gaps <= unsupported:
            if earliest is None:
                earliest = i
        else:
            earliest = None
    return earliest


def _observed(run, point):
    """Only count decisions visible at this budget. Version strings never create a contrast."""
    shown = {q["key"]: i for i, q in enumerate(run["questions"][:point["shown"]], 1)}
    return {k: (r["route"], r["ids"], shown.get(k), point["asserted"].get(k))
            for k, r in run["audit"].items()
            if k in shown or k in point["asserted"] or r["route"] == "infer"}


def _reviewed(run, point):
    return not (run["config"].get("unmapped") or point["unreviewed"] or point["relevance_unknown"]
                or point["unreviewed_questions"] or point["missing_responses"])


def _issues(run, observed):
    issues = set()
    for k, (_, _, position, _) in observed.items():
        row = run["audit"][k]
        if (row["defensible"] is False or row["relevant"] is False
                or position and row["worth_asking"] is False):
            issues.add(k)
    return issues


def _difference(old, new, a, b):
    before, errors, unknown, gaps = _outcomes(old, a["asserted"])
    after, now, unchecked, new_gaps = _outcomes(new, b["asserted"])
    saved = a["shown"] - b["shown"]
    lost, gained = before - after, after - before
    left, right = _observed(old, a), _observed(new, b)
    changed = sorted(k for k in left.keys() | right.keys() if left.get(k) != right.get(k))
    previous, current = _issues(old, left), _issues(new, right)
    reviewed = _reviewed(old, a) and _reviewed(new, b)
    harm = bool(lost or now - errors or current - previous)
    improvement = bool(gained or errors - now or previous - current)
    if old["config"].get("unmapped") or new["config"].get("unmapped"):
        verdict = "inconclusive"
    elif harm:
        verdict = "tradeoff" if improvement or saved > 0 else "regression"
    elif (not changed or not reviewed or unchecked != unknown
          or new_gaps - gaps or (not after and saved != 0)):
        verdict = "inconclusive"
    elif saved > 0:
        verdict = "fewer_questions"
    elif saved < 0:
        verdict = "tradeoff" if improvement else "more_questions"
    else:
        verdict = "better_quality" if improvement else "same"
    return dict(baseline_budget=a["budget"], candidate_budget=b["budget"],
                baseline_shown=a["shown"], candidate_shown=b["shown"],
                exercised=len(changed), changed=changed, reviewed=reviewed,
                new_review_issues=sorted(current-previous), removed_review_issues=sorted(previous-current),
                verdict=verdict, saved=saved, gained=sorted(gained), lost=sorted(lost),
                lost_one_event=sorted(k for k in lost if old["audit"][k]["one_event"]),
                new_errors=sorted(now-errors), removed_errors=sorted(errors-now),
                newly_unjudged=sorted(unchecked-unknown), new_ungrounded=sorted(new_gaps-gaps))


def compare(baseline, candidate, *, stage="selection"):
    """Compare independent JSON reports for the same person, never a pooled score."""
    for report in (baseline, candidate):
        if (report.get("sha256") != digest({k: v for k, v in report.items() if k != "sha256"})
                or report["case"]["protocol"] != PROTOCOL):
            raise ValueError("Changed or incompatible evaluation report")
    if baseline["case"] != candidate["case"]:
        raise ValueError("Different participant, evidence, reference, script, date or split")
    if stage not in ("selection", "discovery"):
        raise ValueError("Unknown evaluation stage")
    if stage == "selection" and any(baseline["config"].get(k) != candidate["config"].get(k)
                                    for k in ("candidates", "prediction")):
        raise ValueError("Different candidate propositions or citations — use discovery for changed inputs")
    a, b = baseline["checkpoints"], candidate["checkpoints"]
    paired = [_difference(baseline, candidate, x, y) for x, y in zip(a, b, strict=True)]
    shorter = _difference(baseline, candidate, a[-1], b[1])
    # Never advertise a saving by trading away blind accuracy or a checkpoint.
    safe = all((not x["exercised"] or x["verdict"] in ("same", "better_quality", "fewer_questions"))
               for x in paired)
    reviewed = paired[-1]["reviewed"]
    target = _outcomes(baseline, a[-1]["asserted"])
    old_cost, new_cost = _cost(baseline, target), _cost(candidate, target)
    return dict(baseline=baseline["config"]["version"], candidate=candidate["config"]["version"],
                baseline_digest=baseline["sha256"], candidate_digest=candidate["sha256"],
                stage=stage, paired=paired, primary_budget=5, five_vs_ten=shorter,
                reviewed=reviewed,
                sustained_quality_cost=dict(baseline=old_cost, candidate=new_cost),
                fewer_at_preserved_quality=bool(safe and reviewed and target[0] and paired[-1]["saved"] > 0))


if __name__ == "__main__":
    from argparse import ArgumentParser
    from pathlib import Path

    parser = ArgumentParser(description="Compare two private offline evaluation reports")
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--stage", choices=("selection", "discovery"), default="selection")
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.baseline.read_text()),
                             json.loads(args.candidate.read_text()), stage=args.stage), indent=2))
