"""Historical schema-policy replay only. Do not use for new connections.

Pass screened cards to normal connections. For a restricted source, pass
only the selected connection's trusted owner snapshot. Raw local records
are processed before any prompt construction and have no provider route.
"""
from copy import deepcopy
from dataclasses import dataclass
from uuid import UUID

import origin_evidence
import prepare_internal_recall as prep
import sol_anchors as core
import source_policy
from portfolio_review import check, digest, SOURCE_QUESTION_LIMIT
from source_deck import SourceDeck, _seal
from speculative_interview import _Node
from written_ontology import sol_fitness as fitness
from written_ontology.healthkit import _datetime


@dataclass(frozen=True)
class _Signal:
    field: str
    # One importer action or computed summary, never a statement about a person.
    window: str = ""
    target: str = ""


def _hours_consistent(records, bins):
    total = sum(bins.values())
    for kind, key, extra in fitness._eligible_rows(records):
        if kind != "activity_hour":
            continue
        try:
            hour = fitness._number(extra, "hour", 23, integer=True)
            share = fitness._number(extra, "share", 1)
        except (TypeError, ValueError, OverflowError):
            return False
        if hour is None or key != f"{hour:02}:00":
            return False
        if share is not None:
            # Native shares are rounded to four decimals, counts to whole
            # steps. The unrounded denominator may differ by 24 half-steps.
            tolerance = 0.5 + 12 * share + 0.00005 * (total + 12)
            if abs(bins[key] - total * share) > tolerance:
                return False
    return True


def _latest_workout(records, workouts):
    """Do not call an earlier valid entry the latest when a newer one was rejected."""
    if not workouts:
        return None
    latest = max(_datetime(w[0]) for w in workouts)
    candidates = set()
    for row in records:
        if row.get("data_type") != "workout" or not fitness._active(row):
            continue
        extra = row.get("extra", {})
        start = _datetime(extra.get("started_at", extra.get("start", extra.get("start_at"))))
        if start is None or start > latest:
            return None
        if start == latest:
            candidates.add(row.get("item_id"))
    if len(candidates) == 1 and sum(_datetime(w[0]) == latest for w in workouts) == 1:
        return _Signal("workout", target=latest.isoformat())
    return None


def _activity(records, at):
    days, workouts, hours = fitness._observations(records, at)
    # A log is more specific than aggregate steps. Count each measurement
    # window only once, even if all three overlapping views are present.
    if workout := _latest_workout(records, workouts):
        return workout
    # Six-hour bands have identical exposure. A partial histogram, zero
    # steps or a tie cannot identify one highest time band.
    bins = {stamp: steps for stamp, steps, _ in hours}
    if len(bins) == 24 and None not in bins.values() and _hours_consistent(records, bins):
        values = [bins[f"{h:02}:00"] for h in range(24)]
        labels = ("between midnight and 6 am", "in the morning",
                  "in the afternoon", "in the evening")
        totals = [sum(values[i:i+6]) for i in range(0, 24, 6)]
        if totals.count(max(totals)) == 1:
            return _Signal("activity_hour", labels[totals.index(max(totals))])
    if any(steps and steps > 0 for _, _, steps, _ in days):
        return _Signal("activity_day")
    return None


def _area(records):
    pins = [r for r in records if r.get("data_type") == "place"
            and r.get("item_id") == "current"]
    if not pins:
        return None
    # Do not select a previous version over a tombstone or conflicting pin.
    extra = pins[0].get("extra")
    if not isinstance(extra, dict) or not fitness._active(extra) or not all(
            fitness._active(r) and r.get("extra") == extra for r in pins):
        return None
    if any(origin_evidence._name(extra.get(k)) for k in ("city", "region", "country")):
        return _Signal(source_policy.PLACE)
    return None


def _eligible(item, owner, source):
    check("payload" not in item and item.get("source", source) == source)
    extra = item.get("extra", {})
    if isinstance(extra, str):
        keys = [part.split("=", 1)[0].strip().casefold()
                for part in extra.split(";") if "=" in part]
        check(len(set(keys)) == len(keys) and all(keys))
        extra = prep._extra(item)
    check(isinstance(extra, dict) and extra.get("source", source) == source)
    prep._owner(item, owner)
    prep._owner(extra, owner, required=False)
    return all(prep._active(x) and fitness._active(x) for x in (item, extra))


def _local_signal(source, owner, snapshot):
    owner = UUID(owner)
    check(snapshot.get("table") == "summary_distilled_records")
    check(_eligible(snapshot, owner, source) and len(snapshot["connections"]) == 1)
    prep._check_connections(owner, {source}, snapshot["connections"])
    connection, = snapshot["connections"]
    check(_eligible(connection, owner, source))
    at = prep._utc(snapshot.get("at") or snapshot["captured_at"])
    if "captured_at" in snapshot:
        check(prep._utc(snapshot["captured_at"]) == at)
    since = prep._utc(connection["connected_at"]) if "connected_at" in connection else None
    check(since is None or since <= at)
    current = (prep._utc(connection["last_distilled_at"])
               if connection.get("last_distilled_at") else None)
    if current:
        check(current <= at and (since is None or since <= current))
    check(isinstance(snapshot["records"], list))
    records = []
    generations = set()
    for r in snapshot["records"]:
        check(r.get("source") == source)
        eligible = _eligible(r, owner, source)
        when = prep._utc(r["distilled_at"]) if "distilled_at" in r else None
        if current:
            # The summary view can retain older items absent from the new import.
            check(when is not None and when <= current)
            if when < current:
                continue
        if when is not None:
            check(when <= at and (since is None or since <= when))
        generations.add(when)
        if not eligible:
            # Keep vetoes in the item group instead of reviving an earlier version.
            r["excluded"] = True
        if isinstance(r.get("extra"), str):
            r["extra"] = prep._extra(r)
        if r.get("data_type") == "activity_day":
            check(r.get("extra", {}).get("date", r.get("item_id")) == r.get("item_id"))
        records.append(r)
    check(len(generations) <= 1)
    if "record_count" in connection:
        n = connection["record_count"]
        check(type(n) is int and n == len(records))
    snapshot["records"] = records
    if source == "health":
        return _activity(records, at)
    check(source == "location")
    return _area(records)


def _episode(cards):
    for c in cards:
        core._check_card(c)
    ids = [r["id"] for r in cards]
    check(all(type(i) is str and i.strip() for i in ids) and len(set(ids)) == len(ids))
    events = [c.get("event") for c in cards]
    check(all(e is None or type(e) is str and e.strip() and e.strip() == e for e in events))
    if events[0] and len(set(events)) == 1 and len({c["action"] for c in cards}) == 1:
        action = cards[0]["action"]
        if action == "Scheduled flight leg" and len(cards) > 1:
            action = "Scheduled flight journey"
        return _Signal(action)
    return None


def _offline(*_):
    raise ValueError("No authorized provider for this connection")


def _branch(state, signal, rule, *, opening):
    """Reconstruct the same answer state as the serial host, entirely offline."""
    if opening:
        candidates = rule["verify"]
        result = dict(claims=[], anchors=[], note=rule["stop"])
        claims = result["claims"]
    else:
        candidates = (rule["confirmed"] if len(state.history) == 1
                      and core._yes(state.history[-1]) else ())
        result = dict(changes=[], new_claims=[], anchors=[], note=rule["stop"])
        claims = result["new_claims"]
    if candidates:
        item, = candidates
        n = 1 + len(state.history)
        question = item["question"].replace("[window]", signal.window)
        claims.append(dict(id=n, subject=item["subject"], form="concept", relation="context",
                           question=question, support=list(range(1, len(state.cards)+1)),
                           against=[], testimony=[] if opening else [1],
                           logic=item["logic"], alternative=item["alternative"]))
        # The generated explanation of a No may suggest a different motive.
        # Display the factual reason. Only _record determines the answer's effect.
        result["anchors"].append(dict(target=n, kind="consolidation" if opening else "extension",
                                      clarifies=[], why=item["logic"]))
    assessed = core._assess(state, result, turn=not opening)
    check(not assessed.rejected, "Rejected local rule")
    node = _Node(result=core.Interview(assessed, _offline))
    if assessed.queue:
        node.target = assessed.queue[0]["target"]
        node.children = {
            choice:_branch(core._record(assessed, node.target, choice), signal, rule, opening=False)
            for choice in core.CHOICES
        }
    return node


def _local_tree(source, signal, rule, cards=None, *, reference=None):
    if cards is None:
        # Opaque, revision-local reference. Do not copy any raw values to a
        # claim ledger, a reader or an answer, even for a later combined run.
        cards = [dict(source=source, id=reference,
                      action=signal.field if signal else "unavailable")]
    state = core._State(cards, [], [], [], [], {}, [], "", False, SOURCE_QUESTION_LIMIT,
                        local_only=True)
    if not signal:
        rule = dict(verify=[], confirmed=[], stop="No eligible observation for this connection.")
    root = _branch(state, signal, rule, opening=True)
    return _seal(root, (), SOURCE_QUESTION_LIMIT)


class ConnectedDeck(SourceDeck):
    """One connected source. The host supplies the same revision guard as SourceDeck.

    For Health and Location require a local owner grant in authorize. Supply
    only that source's records, owner_id, at, and connection metadata. Other
    sources accept only pre-screened cards, with a separate approved reader
    for general analysis. A missing reader never enables external access.
    """
    def __init__(self, source, reader=None, *, owner=None, authorize, **options):
        self._source = core._group(source)
        self._owner = owner
        if source in core.filters.LOCAL:
            check(isinstance(owner, str) and owner.strip())
            reader = None
        super().__init__(_offline if reader is None else reader, authorize=authorize, **options)

    def _prepare_tree(self, data):
        source = self._source
        if source in core.filters.LOCAL:
            snapshot = deepcopy(data)
            signal = _local_signal(source, self._owner, snapshot)
            rule = source_policy.load()[signal.field] if signal else None
            return _local_tree(source, signal, rule, reference=digest(
                [source, vars(signal) if signal else None, snapshot]))
        cards = deepcopy(list(data))
        check(cards and all(core._group(c["source"]) == source for c in cards))
        if source in prep.CALENDARS:
            signal = _episode(cards)
            if signal:
                rule = source_policy.load()[signal.field]
                if rule["verify"]:
                    return _local_tree(source, signal, rule, cards)
        return super()._prepare_tree(cards)


@dataclass(frozen=True)
class Handoffs:
    approved: tuple
    local: tuple


def partition_handoffs(interviews):
    """Keep on-device context apart from the authorized combined review.

    This partition grants no permission. The host must still recheck grants
    for the original imports and the new purpose before after_personality.
    """
    groups = set()
    approved, local = [], []
    for interview in interviews:
        check(type(interview) is core.Interview)
        state = interview._state
        check(not state.global_phase and not state.queue)
        source, = {core._group(c["source"]) for c in state.cards}
        check(source not in groups)
        groups.add(source)
        if state.local_only:
            check(all(c["relation"] == "context" for c in state.claims))
            local.append(interview)
        else:
            check(source not in core.filters.LOCAL)
            approved.append(interview)
    return Handoffs(tuple(approved), tuple(local))
