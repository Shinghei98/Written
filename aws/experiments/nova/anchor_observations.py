"""Owner-local observations for a single authorized import, without inference.

The caller verifies provenance, purpose, active consent and revision. Health
is exclusively for the owner's private fitness review. Never use these rows
for matchmaking, the combined interview, or cross-source corroboration.
"""
from collections import defaultdict
from datetime import date, timedelta, timezone
from math import fsum
from statistics import median
from uuid import UUID

import origin_evidence
import prepare_internal_recall as prep
from portfolio_review import check, digest, safe
from written_ontology import sol_fitness as fitness
from written_ontology.healthkit import _datetime


_LOG = "Logged workouts"
_DAY = "Daily step totals"
_HOUR = "Steps by clock hour"
_PLACE = "Saved area"
ACTIONS = {"health": frozenset((_LOG, _DAY, _HOUR)), "location": frozenset((_PLACE,))}


def _eligible(item, owner, source):
    check(type(item) is dict and "payload" not in item and item.get("source", source) == source)
    extra = item.get("extra", {})
    if isinstance(extra, str):
        parts = [p for p in extra.split(";") if p.strip()]
        check(all("=" in p for p in parts))
        keys = [p.split("=", 1)[0].strip().casefold() for p in parts]
        check(len(set(keys)) == len(keys) and all(keys))
        extra = prep._extra(item)
    check(type(extra) is dict and "payload" not in extra and extra.get("source", source) == source)
    prep._owner(item, owner)
    prep._owner(extra, owner, required=False)
    valid = all(prep._active(x) and fitness._active(x) for x in (item, extra))
    return valid, extra


def _records(source, owner, snapshot):
    check(type(snapshot) is dict and snapshot.get("table") == "summary_distilled_records")
    check(_eligible(snapshot, owner, source)[0])
    connections = snapshot["connections"]
    check(type(connections) is list and len(connections) == 1)
    connection, = connections
    check(_eligible(connection, owner, source)[0])
    prep._check_connections(owner, {source}, connections)
    at = prep._utc(snapshot["at"] if "at" in snapshot else snapshot["captured_at"])
    if "captured_at" in snapshot:
        check(prep._utc(snapshot["captured_at"]) == at)
    since = prep._utc(connection["connected_at"]) if "connected_at" in connection else None
    check(since is None or since <= at)
    current = (prep._utc(connection["last_distilled_at"])
               if connection.get("last_distilled_at") else None)
    if current:
        check(current <= at and (since is None or since <= current))
    check(type(snapshot["records"]) is list)
    records, generations = [], set()
    for row in snapshot["records"]:
        valid, extra = _eligible(row, owner, source)
        check(row["source"] == source and row["data_type"] in prep.DISTILLED[source])
        when = prep._utc(row["distilled_at"]) if "distilled_at" in row else None
        if current:
            # The summary view may retain items absent from a newer import.
            check(when is not None and when <= current)
            if when < current:
                continue
        if when is not None:
            check(when <= at and (since is None or since <= when))
        generations.add(when)
        if row["data_type"] == "activity_day":
            check(extra.get("date", row.get("item_id")) == row.get("item_id"))
        # Python compares True == 1. Mark malformed typed copies before
        # sol_fitness compares duplicate payloads, independent of their order.
        if any(type(extra.get(k)) is bool for k in ("steps", "hour", "share", "duration_min")):
            valid = False
        # Keep inactive copies in their provider group as vetoes. Avoid
        # copying names, creator, detail or any other unstructured fields.
        records.append(dict(source=source, data_type=row["data_type"], item_id=row.get("item_id"),
                            extra=extra, excluded=not valid))
    check(len(generations) <= 1)
    if "record_count" in connection:
        n = connection["record_count"]
        check(type(n) is int and n == len(records))
    return records, next(iter(generations), None) or current or at


def _minutes(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _workouts(rows, at):
    # A typed identifier can supply a controlled activity label. The device
    # display name, recording app and all unrecognized text stay out.
    logs = set()
    for _, extra in rows:
        try:
            if any(len({_datetime(extra[k]) for k in fields if k in extra}) > 1
                   for fields in (("start", "start_at", "started_at"), ("end", "end_at"))):
                continue
            labels = {fitness._ACTIVITY_TYPES.get(fitness.normalize_text(extra[k]))
                      for k in ("workout_type", "activity_type") if k in extra}
            if len(labels) > 1 or None in labels:
                continue
            entry = fitness._workout(extra, at)
            if entry is None:
                continue
            stamp, label, _ = entry
            start = _datetime(stamp).astimezone(timezone.utc)
            end = _datetime(extra.get("end", extra.get("end_at")))
            minutes = fitness._number(extra, "duration_min", 1440, minimum=1)
            if minutes is None:
                minutes = (end - start).total_seconds() / 60
            stop = end.astimezone(timezone.utc) if end else start + timedelta(minutes=minutes)
            logs.add((start, stop, label, minutes))
        except (ValueError, TypeError, OverflowError):
            continue

    # Equal typed intervals count once. If non-identical recordings overlap,
    # do not pick a device or treat both as independent minutes of activity.
    ordered = sorted(logs)
    groups = defaultdict(list)
    last_end = None
    for i, (start, stop, label, duration) in enumerate(ordered):
        collision = ((last_end is not None and start < last_end) or
                     (i + 1 < len(ordered) and ordered[i+1][0] < stop))
        last_end = max(last_end or stop, stop)
        groups[label].append((start, None if collision else duration))
    for label, entries in sorted(groups.items()):
        minutes = [m for _, m in entries if m is not None]
        weeks = {t.date().isocalendar()[:2] for t, _ in entries}
        recent = sum(at - t < timedelta(days=28) for t, _ in entries)
        total = _minutes(fsum(minutes)) + " minutes" if minutes else "unavailable"
        yield (f"{label}. Distinct logs={len(entries):,}, UTC weeks with logs={len(weeks):,}, "
               f"logs in 28 days before import={recent:,}. "
               f"Recorded minutes from {len(minutes):,} non-overlapping logs={total}. "
               f"Overlapping logs excluded from minutes={len(entries)-len(minutes):,}. "
               "Monitoring coverage unknown. May overlap step totals.")


def _daily(rows, at):
    # Native day keys are device-local dates. The UTC import date may be
    # one day behind them. Never guess which local day a UTC workout belongs to.
    latest = (at + timedelta(hours=14)).date()
    days = {}
    for key, extra in rows:
        try:
            day = date.fromisoformat(key)
            if day.isoformat() != key or day > latest:
                continue
            days[day] = fitness._number(extra, "steps", 200_000, integer=True)
        except (ValueError, TypeError, OverflowError):
            continue
    measured = {d: n for d, n in days.items() if n is not None}
    if not measured:
        return None
    span = (max(days) - min(days)).days + 1
    parts = [f"Device-local days with recorded steps={len(measured):,} of {span:,} spanned, "
             f"missing within span={span-len(measured):,}, explicit zeros={sum(n == 0 for n in measured.values()):,}",
             f"Recorded total={sum(measured.values()):,} steps",
             f"Range per measured day={min(measured.values()):,} to {max(measured.values()):,} steps"]
    for name, weekend in (("Mon-Fri", False), ("Sat-Sun", True)):
        counts = [n for d, n in measured.items() if (d.weekday() >= 5) == weekend]
        if counts:
            parts.append(f"{name} median={median(counts):,} steps across {len(counts):,} days")
    return ". ".join(parts) + ". Coverage outside span unknown. May overlap hourly counts and workouts."


def _hourly(rows):
    # The importer sums each clock hour across its whole collection window.
    # Partial or ambiguous histograms cannot establish a distribution.
    bins = {}
    for key, extra in rows:
        try:
            hour = fitness._number(extra, "hour", 23, integer=True)
            steps = fitness._number(extra, "steps", 20_000_000, integer=True)
            share = fitness._number(extra, "share", 1)
        except (ValueError, TypeError, OverflowError):
            return None
        if hour is None or steps is None or key != f"{hour:02}:00" or hour in bins:
            return None
        bins[hour] = steps, share
    if len(bins) != 24:
        return None
    total = sum(steps for steps, _ in bins.values())
    shares = [s for _, s in bins.values() if s is not None]
    allowance = len(shares) * 0.00005 + 1e-9
    if not total or fsum(shares) > 1 + allowance or (len(shares) == 24 and fsum(shares) < 1 - allowance):
        return None
    for steps, share in bins.values():
        # Native shares round to four decimals. The total may differ by
        # 24 half-steps from the unrounded denominator.
        if share is not None:
            tolerance = 0.5 + 12 * share + 0.00005 * (total + 12)
            if abs(steps - total * share) > tolerance:
                return None
    counts = " ".join(f"{h:02}h={bins[h][0]:,}" for h in range(24))
    return ("Device clock-hour step totals, 24/24 bins. Days covered unknown. "
            "May overlap daily totals and workouts. " + counts)


def _fitness(records, at):
    # sol_fitness groups exact provider revisions and withholds conflicting
    # versions and tombstones before any arithmetic.
    groups = defaultdict(list)
    for kind, key, extra in fitness._eligible_rows(records):
        groups[kind].append((key, extra))
    for context in _workouts(groups["workout"], at):
        yield _LOG, context
    if day := _daily(groups["activity_day"], at):
        yield _DAY, day
    if hour := _hourly(groups["activity_hour"]):
        yield _HOUR, hour


def _area(records, approved_city):
    pins = [r for r in records if r["item_id"] == "current"]
    if not pins or any(r["excluded"] or r["extra"] != pins[0]["extra"] for r in pins):
        return
    levels = {k: value for k in ("city", "region", "country")
              if (value := origin_evidence._name(pins[0]["extra"].get(k)))}
    if levels:
        context = "One saved place. Populated fields=" + ", ".join(levels) + "."
        if approved_city is not None:
            from calendar_places import municipal_names
            check(type(approved_city) is str and
                  (approved_city == levels.get("city") or
                   approved_city in municipal_names(levels.get("region")))
                  and safe(approved_city, 64))
            context += " Approved city=" + approved_city + "."
        yield _PLACE, context + " Selection method and relationship to this area unknown."


def project(source, owner, snapshot, *, approved_city=None):
    """Return bounded, anonymous display fields for one trusted local snapshot.

    Health is for a separate owner-only fitness review. The caller must
    authorize it for that purpose. Location defaults to field levels only.
    Pass approved_city only for an expressly approved, verified city name.
    Neither IDs nor coverage confer consent or establish independence.
    """
    try:
        check(type(source) is str and source in ACTIONS)
        check(source == "location" or approved_city is None)
        owner = UUID(str(owner))
        check(owner.int)
        rows, at = _records(source, owner, snapshot)
        summaries = list(_fitness(rows, at) if source == "health" else _area(rows, approved_city))
        # The three fitness views may represent the same movement. One
        # event prevents counting the same import as three independent votes.
        event = digest(["local-observations-v1", str(owner), source, at.isoformat(), summaries])
        cards = []
        for action, context in summaries:
            check(action in ACTIONS[source] and safe(context, 500))
            cards.append(dict(id=digest([event, action, context]), source=source, action=action,
                              context=context, date=None, event=event))
        return cards
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise ValueError("Invalid or ineligible owner observation snapshot") from None
