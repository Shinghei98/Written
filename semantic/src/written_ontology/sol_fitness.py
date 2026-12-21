"""Offline owner review of recorded fitness data. No model or profile inputs."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from html import escape

from .healthkit import _ACTIVITY_TYPES, _datetime, _finite_number, ingest_healthkit_rows
from .normalize import normalize_text


def _active(scope: dict) -> bool:
    flags = ("synthetic", "is_synthetic", "excluded", "is_excluded", "removed",
             "marked_removed", "markedRemoved", "revoked", "is_revoked", "deleted")
    return (
        scope.get("lifecycle_state", "active") == "active"
        and scope.get("active", True) is True
        and scope.get("origin", "live") == "live"
        and "removed_by_user" not in scope
        and all(scope.get(k) in (None, "") for k in (
            "removed_at", "revoked_at", "excluded_at", "deleted_at", "disconnected_at"))
        and all(str(scope.get(k, False)).strip().casefold() in ("0", "false") for k in flags)
    )


def _eligible_rows(records: list):
    # A tombstone or an unordered revision invalidates the whole provider item.
    items = defaultdict(list)
    for row in records:
        if not isinstance(row, dict) or row.get("source") != "health":
            continue
        kind, key = row.get("data_type"), row.get("item_id")
        if kind not in ("activity_day", "activity_hour", "workout") or not isinstance(key, str) or not key.strip():
            continue
        if not key.isprintable():
            continue
        items[kind, key.strip()].append(row)
    for (kind, key), versions in items.items():
        if not all(_active(r) and isinstance(r.get("extra"), dict) and _active(r["extra"])
                   for r in versions):
            continue
        extra = versions[0]["extra"]
        if all(v["extra"] == extra for v in versions):
            yield kind, key, extra


def _number(extra, key, maximum, *, integer=False, minimum=0):
    if key not in extra:
        return None
    value = _finite_number(extra[key], minimum=minimum, maximum=maximum, integer=integer)
    if value is None:
        raise ValueError("Invalid fitness measurement")
    return value


def _workout(extra: dict, at: datetime):
    # HealthKitDistiller uses started_at and puts a display name in the raw row.
    # Only the typed contract can supply a sport. Never interpret a name as one.
    start = _datetime(extra.get("started_at", extra.get("start", extra.get("start_at"))))
    if start is None or start > at:
        return None
    label = "Recorded workout"
    if "activity_type" in extra or "workout_type" in extra:
        code = extra.get("activity_type", extra.get("workout_type"))
        activity = _ACTIVITY_TYPES.get(normalize_text(code)) if isinstance(code, str) else None
        if not activity:
            return None
        label = activity[1]
    elif "started_at" not in extra:
        return None
    minutes = _number(extra, "duration_min", 1440, minimum=1)
    if "end" in extra or "end_at" in extra:
        end = _datetime(extra.get("end", extra.get("end_at")))
        if end is None or not start < end <= at:
            return None
        elapsed = (end - start).total_seconds() / 60
        if not 1 <= elapsed <= 1440 or (minutes is not None and minutes > elapsed + 0.5):
            return None
        if minutes is None:
            minutes = elapsed
    if minutes is None or start + timedelta(minutes=minutes) > at:
        return None
    return start.isoformat(), label, f"{minutes:,.2f}".rstrip("0").rstrip(".")


def _observations(records: list, at: datetime):
    days, workouts, bins = defaultdict(set), [], []
    for kind, key, extra in _eligible_rows(records):
        try:
            if kind == "activity_day":
                day = date.fromisoformat(extra.get("date", key))
                if day > at.date():
                    continue
                minutes = _number(extra, "exercise_min", 1440, integer=True)
                steps = _number(extra, "steps", 200_000, integer=True)
                kcal = _number(extra, "active_kcal", 10_000)
                if any(v is not None for v in (minutes, steps, kcal)):
                    days[day.isoformat()].add((minutes, steps, kcal))
            elif kind == "activity_hour":
                # Only already bounded numbers enter the legacy key/value parser.
                data = dict(hour=_number(extra, "hour", 23, integer=True),
                            steps=_number(extra, "steps", 20_000_000, integer=True),
                            share=_number(extra, "share", 1))
                bins.append(dict(source="health", data_type=kind, item_id=key,
                                 extra=";".join(f"{k}={v}" for k, v in data.items() if v is not None)))
            elif session := _workout(extra, at):
                workouts.append(session)
        except (TypeError, ValueError, OverflowError):
            continue
    daily = [(day, *next(iter(values))) for day, values in days.items() if len(values) == 1]
    hourly = [(f"{r.values['hour']:02d}:00", r.values.get("steps"),
               f"{r.values['share']:.2%}" if "share" in r.values else None)
              for r in ingest_healthkit_rows(bins).records]
    return sorted(daily, reverse=True), sorted(workouts, reverse=True), sorted(hourly)


def _section(title, header, rows, summary):
    if not rows:
        return f"<section><h2>{title}</h2><p>Coverage is unknown.</p></section>"

    def cell(value):
        if value is None:
            return "—"
        return escape(f"{value:,}" if isinstance(value, (float, int)) else value)

    headings = "".join(f'<th scope="col">{h}</th>' for h in header)
    body = "".join("<tr>" + "".join(f"<td>{cell(v)}</td>" for v in row) + "</tr>" for row in rows)
    return (f"<section><h2>{title}</h2><p>{summary}</p><details><summary>Inspect records</summary>"
            f'<div><table aria-label="{title}"><thead><tr>{headings}</tr></thead>'
            f"<tbody>{body}</tbody></table></div></details></section>")


def render_fitness(snapshot: dict, grants: dict) -> str:
    """Require a current trusted owner export and a separate local fitness grant.

    The caller verifies provenance, ownership and ongoing authorization. This
    function cannot establish those facts or authorize any other use.
    """
    if (not isinstance(grants, dict) or grants.get("health") != "owner_fitness_local"
            or not _active(grants)
            or not isinstance(snapshot, dict) or not _active(snapshot)
            or not isinstance(snapshot.get("connections"), list)
            or not all(isinstance(c, str) for c in snapshot["connections"])
            or "health" not in snapshot["connections"]):
        raise ValueError("Active owner fitness access required")
    at = _datetime(snapshot.get("at"))
    if at is None or not isinstance(snapshot.get("records"), list):
        raise ValueError("Expected a timestamped owner snapshot")
    daily, workouts, hourly = _observations(snapshot["records"], at)
    dates = len({w[0][:10] for w in workouts})
    workout_summary = (f"{len(workouts)} workout record{'s' if len(workouts) != 1 else ''} · "
                       f"{dates} recorded date{'s' if dates != 1 else ''}")
    summary = f"{len(daily)} recorded days"
    if len(daily) == 1:
        summary = f"1 recorded day · {daily[0][0]}"
    elif daily:
        summary += f" · {daily[-1][0]} to {daily[0][0]}"
    return "\n".join((
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">',
        '<meta name="robots" content="noindex,nofollow">',
        "<title>Written · Private fitness log</title>",
        "<style>body{background:#f6f5ef;color:#192e28;font:16px/1.55 system-ui}"
        "main{max-width:860px;margin:auto;padding:5vw}h1,h2{font-family:Georgia,serif;margin:0}"
        "section{margin:20px 0;padding:20px;background:white;border-radius:16px}"
        "summary{cursor:pointer;color:#245946}div{overflow:auto}table{border-collapse:collapse;"
        "width:100%;font-variant-numeric:tabular-nums}td,th{text-align:left;padding:10px;"
        "border-bottom:1px solid #dbdfd8;white-space:nowrap}</style></head><body><main>",
        "<h1>Private fitness log</h1>",
        f"<p>Apple Health · Owner only · Snapshot {escape(at.isoformat())}</p>",
        "<p>Missing days and dashes mean unknown coverage. Daily totals and hourly bins may "
        "include the same movement as workouts. Keep these counts separate.</p>",
        _section("Workouts", ("Recorded start", "Activity", "Minutes"), workouts, workout_summary),
        _section("Daily activity", ("Date", "Exercise minutes", "Steps", "Active kcal"), daily, summary),
        _section("Hourly steps", ("Hour", "Steps", "Share of steps"), hourly,
                 f"{len(hourly)} of 24 hourly bins · Aggregated across the source window. Dates unknown."),
        "</main></body></html>",
    ))
