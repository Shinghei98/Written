"""Objective local inventory of one authorized source, before any inference.

An observation is a screened action on an object. An aggregate is arithmetic
over cited observations. Neither stores a personal relationship, confidence,
motivation, answer or forecast. Health, measurements and this complete local
inventory do not constitute a transport payload.
"""
from collections import defaultdict
from math import fsum, isfinite

from portfolio_review import check, key, safe
import staged_interview as st


def _rows(p):
    """Preserve source-local numbers, even for rows that cannot support a claim."""
    check(p.scope.mode == "source" and p.visible <= p.scope.sources)
    check(p.scope.sources <= st.prep.SUPPORTED | st.prep.PERSONALITY_PROVIDERS)
    eligible = {r[0] for r in st._observations(p)}
    for n, source, action, description in p.rows.values():
        card = p.cards[n-1]
        check(not {"claim", "relationship", "inference", "hypothesis", "answer"}.intersection(card)
              and card.get("kind", "observation") == "observation",
              "expected an observation from an authorized importer")
        check(safe(action, 90), "invalid action")
        # Keep the projected object, not dates, event keys, owner IDs, appended
        # metadata or an interpretation produced by an earlier model.
        subject = description.partition(" · ")[0]
        # Preserve only kinds defined for imported Personality observations.
        # AI summaries and interview answers have separate representations.
        if source in st.prep.PERSONALITY_PROVIDERS:
            literal = action in ("said", "did", "chat", "plan", "draft")
        else:
            literal = key(action.replace("_", " ")) not in (
                "claim", "inference", "hypothesis", "interpretation", "unverified ai interpretation",
                "answer", "testimony", "user testimony", "aggregate")
        use = n in eligible and literal and safe(subject, len(subject))
        yield dict(kind="observation", id=n, source=source, action=action,
                   object=subject if use else "", eligible=use, unit=p.units.get(n, -1))


def _summary(rows, refs):
    first = rows[refs[0]]
    return dict(kind="aggregate", source=first["source"], action=first["action"],
                object=first["object"], refs=refs, records=len(refs),
                units=len({rows[n]["unit"] for n in refs}))


def _measured(rows, events, measurements, weeks):
    """Only an importer can supply additive values and a known complete window.

    The caller assigns a one-based relative week to each measurement. No dates
    or units are guessed from free text. Event copies count once. Without an
    event identity, repeated copies in one decision and week cannot be added.
    """
    check(type(weeks) is int and weeks > 0, "expected a complete observation window")
    seen, per_ref, per_event, records = set(), {}, {}, defaultdict(list)
    for item in measurements:
        check(type(item) is dict and set(item) == {"ref", "week", "metric", "value"})
        ref, week, metric, value = (item[k] for k in ("ref", "week", "metric", "value"))
        check(type(ref) is int and ref in rows and rows[ref]["eligible"])
        check(type(week) is int and 1 <= week <= weeks)
        check(metric in ("duration_minutes", "distance_metres", "count"))
        check(type(value) in (int, float) and 0 <= value and value <= 2**53
              and isfinite(value) and (metric != "count" or type(value) is int))
        check((ref, metric) not in seen, "duplicate measurement")
        seen.add((ref, metric))
        row = rows[ref]
        group = (row["source"], row["action"], row["object"], metric)
        event = ("event", events[ref]) if ref in events else ("unit", row["unit"], week)
        # A row or its mirrored event cannot be assigned two different weeks.
        check(per_ref.setdefault(ref, week) == week and per_event.setdefault(event, week) == week,
              "conflicting week")
        records[group].append((ref, event, week, value))
        row.setdefault("measurements", []).append(dict(week=week, metric=metric, value=value))

    for group, items in sorted(records.items()):
        values = {}
        for _, event, _, value in items:
            check(values.setdefault(event, value) == value, "conflicting duplicate values")
        metric = group[-1]
        total = sum(values.values()) if metric == "count" else fsum(values.values())
        refs = sorted(ref for ref, *_ in items)
        yield dict(_summary(rows, refs), metric=metric, total=total,
                   samples=len(values), weeks=weeks,
                   recorded_weeks=len({week for _, _, week, _ in items}),
                   mean_per_week=total / weeks)


def inventory(p, *, measurements=(), weeks=None):
    """Return local observations and separate rollups in one numeric namespace.

    Optional importer measurements are {ref, week, metric, value}. Pass weeks
    only for a complete monitored window. Its mean includes weeks with zero
    records and describes logged amounts, never what a person routinely does.
    """
    p.current()
    rows = {row["id"]: row for row in _rows(p)}
    groups = defaultdict(list)
    for row in rows.values():
        if row["eligible"]:
            groups[row["source"], row["action"], row["object"]].append(row["id"])
    aggregates = [_summary(rows, refs) for _, refs in sorted(groups.items()) if len(refs) > 1]
    if measurements or weeks is not None:
        aggregates.extend(_measured(rows, p.events, measurements, weeks))
    for i, aggregate in enumerate(aggregates, len(rows)+1):
        aggregate["id"] = i
    for row in rows.values():
        if "measurements" in row:
            row["measurements"].sort(key=lambda item: item["metric"])
    p.current()
    return dict(observations=list(rows.values()), aggregates=aggregates)
