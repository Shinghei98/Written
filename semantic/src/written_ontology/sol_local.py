"""Render the local, owner-only source appendix from eligible projections."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from html import escape

from .export_adapter import _default_calendar_classifier, _sanitized_activity_label
from .normalize import normalize_text, parse_semicolon_kv, stable_hash


_CALENDARS = ("apple_calendar", "outlook_calendar")
_GOOGLE_BOOKINGS = {
    "Concert booking", "Tour booking", "Museum or exhibition booking",
    "Dining reservation", "Performance booking",
}
# Display vocabulary of the approved topic projection. An arbitrary title,
# uploader tag, inferred category or unknown provider label cannot enter here.
_YOUTUBE_TOPICS = {
    "Action-adventure games", "Action games", "Asian music", "Classical music",
    "Comedy", "Country music", "Electronic music", "Entertainment", "Fashion",
    "Film", "Food", "Football", "Hip-hop", "Hobbies", "Independent music",
    "J-pop", "Jazz", "K-pop", "Knowledge and learning", "Lifestyle", "Music",
    "Performing arts", "Pop music", "Reggae", "Rhythm and blues", "Rock music",
    "Role-playing games", "Soul music", "Sports", "Strategy games", "Technology",
    "Television", "Travel", "Video-game culture",
}
_YOUTUBE_ACTIONS = {
    "liked_video": "Liked video",
    "playlist_item": "Playlist addition",
    "subscription": "Subscription",
}
_BOOKING_FLAGS = ("user_owned_booking_artifact", "booking_owned_by_user")
_EXCLUSION_FLAGS = ("synthetic", "is_synthetic", "excluded", "removed", "marked_removed", "markedRemoved")
_TRUE = {"1", "true", "yes"}


@dataclass(frozen=True)
class _Card:
    action: str
    label: str
    date: str
    evidence_id: str
    episode: str


def _card(source: str, action: str, label: str, when: str, key: str) -> _Card:
    evidence_id = "local-" + stable_hash("written-private-appendix-v1", source, key)[:24]
    return _Card(action, label, when, evidence_id, stable_hash("written-calendar-episode", key))


def _rows(value: object) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _extra(row: dict) -> dict[str, str]:
    extra = row.get("extra")
    if isinstance(extra, str):
        return parse_semicolon_kv(extra)
    if isinstance(extra, dict):
        return {key: str(value) for key, value in extra.items() if value is not None}
    return {}


def _flag(value: object) -> bool:
    return str(value).strip().casefold() in _TRUE


def _eligible(row: dict, extra: dict[str, str]) -> bool:
    return (
        not row.get("removed_at")
        and all(not scope.get(k) for scope in (row, extra) for k in ("removed_at", "revoked_at", "excluded_at"))
        and all(scope.get("lifecycle_state", "active") == "active" for scope in (row, extra))
        and "removed_by_user" not in row
        and "removed_by_user" not in extra
        and not any(_flag(scope.get(key)) for scope in (row, extra) for key in _EXCLUSION_FLAGS)
    )


def _apple_supported(extra: dict[str, str]) -> bool:
    account = extra.get("account", "").strip().casefold()
    provider = extra.get("provider", "").strip().casefold()
    if any(word in f"{account} {provider}" for word in ("google", "gmail")):
        return False
    kind = extra.get("cal_type", "").strip().casefold()
    return (
        kind == "local"
        or account == "icloud"
        or account.endswith(("@icloud.com", "@me.com", "@mac.com"))
        or (kind == "exchange" and (
            account in {"outlook", "outlook.com", "microsoft 365"}
            or account.endswith(("@outlook.com", "@hotmail.com", "@live.com", "@msn.com"))
        ))
    )


def _calendar_cards(records: list[dict], source: str, *, as_of: str | None = None) -> list[_Card]:
    def elapsed(when: datetime) -> bool:
        if as_of is None:
            return True
        cutoff = datetime.fromisoformat(as_of)
        if cutoff.tzinfo and when.tzinfo:
            return when <= cutoff
        return when.date() < cutoff.date()

    classifier = _default_calendar_classifier()
    calendars: dict[str, list[dict]] = defaultdict(list)
    events = []
    for row in records:
        if row.get("source") != source:
            continue
        extra = _extra(row)
        if row.get("data_type") == "calendar":
            for name in (row.get("item_id"), row.get("name")):
                if isinstance(name, str) and (ref := normalize_text(name)):
                    calendars[ref].append({**row, "extra": extra})
        elif row.get("data_type") == "event" and _eligible(row, extra):
            events.append((row, extra))

    flights = []
    bookings = {}
    for row, extra in events:
        if any(extra.get(k, "").casefold() in {"private", "personal", "confidential"}
               for k in ("sensitivity", "privacy", "class")):
            continue
        if source == "outlook_calendar" and any(
            term in extra.get(field, "").casefold()
            for field in ("account", "provider", "origin") for term in ("google", "gmail")
        ):
            continue
        if extra.get("tz_unresolved") or any(_flag(extra.get(key)) for key in (
            "recurring", "cancelled", "attendee_declined", "shared_third_party",
        )):
            continue
        if extra.get("status", "").strip().casefold() in {"cancelled", "canceled"}:
            continue
        if source == "apple_calendar" and not _apple_supported(extra):
            continue
        ref = normalize_text(extra.get("calendar_id") or extra.get("calendar") or "")
        containers = calendars.get(ref, [])
        if any(
            not _eligible(container, container["extra"])
            or _flag(container["extra"].get("subscribed"))
            or classifier._calendar_is_excluded(container, extra)
            for container in containers
        ) or _flag(extra.get("subscribed")):
            continue
        owned = any(_flag(scope.get(key)) for scope in (row, extra) for key in _BOOKING_FLAGS)
        if _flag(extra.get("booked")):
            extra = {**extra, "booked": "1"}
        try:
            decisions = [classifier.classify({**row, "extra": extra}, calendar_metadata=container)
                         for container in containers or [None]]
        except (ValueError, OverflowError):
            continue
        if any(not decision.included for decision in decisions):
            continue
        decision = decisions[0]
        if decision.flight_segment is not None:
            flights.append(decision.flight_segment)
        activity = decision.booked_activity
        if source != "google_calendar" and activity is not None and activity.starts_at is not None and (
            activity.vendor_key or (source == "apple_calendar" and extra.get("booked") == "1")
            or (owned and extra.get("booked") == "1")
        ):
            bookings[activity.lineage_id] = activity

    cards = []
    journeys = classifier.build_journeys(flights, booked_activities=bookings.values())
    round_trips = set()
    for journey in journeys:
        if not elapsed(journey.ends_at):
            continue
        if journey.round_trip_group_id:
            if journey.round_trip_group_id in round_trips:
                continue
            round_trips.add(journey.round_trip_group_id)
        cards.append(_card(source, "Scheduled flight journey", journey.terminal_label,
                           journey.ends_at.strftime("%Y-%m"),
                           journey.round_trip_group_id or journey.journey_id))
    for activity in bookings.values():
        if not elapsed(activity.starts_at):
            continue
        cards.append(_card(source, "Booking recorded", _sanitized_activity_label(activity),
                           activity.starts_at.strftime("%Y-%m"), activity.lineage_id))
    return cards


def _iso_date(value: object, *, month: bool = False) -> str:
    pattern = r"[0-9]{4}-[0-9]{2}" if month else r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    if isinstance(value, str) and re.fullmatch(pattern, value):
        try:
            date.fromisoformat(value + "-01" if month else value)
        except ValueError:
            return ""
        return value
    return ""


def _projected_cards(expanded: dict) -> tuple[list[_Card], list[_Card]]:
    google = []
    for row in _rows(expanded.get("google_bookings")):
        label, identifier = row.get("label"), row.get("evidence_id")
        when = _iso_date(row.get("date"), month=True)
        if (
            _eligible(row, _extra(row)) and isinstance(label, str) and label in _GOOGLE_BOOKINGS
            and when and isinstance(identifier, str) and re.fullmatch(r"GC-[0-9a-f]{16}", identifier)
        ):
            google.append(_card("google_calendar", "Booking recorded", label, when, identifier))

    youtube = []
    for row in _rows(expanded.get("youtube")):
        action, label, identifier = row.get("action"), row.get("label"), row.get("evidence_id")
        if (
            _eligible(row, _extra(row)) and isinstance(action, str) and action in _YOUTUBE_ACTIONS
            and isinstance(label, str) and label in _YOUTUBE_TOPICS
            and isinstance(identifier, str) and re.fullmatch(r"YT-[0-9a-f]{16}", identifier)
        ):
            youtube.append(_card("youtube", _YOUTUBE_ACTIONS[action], label,
                                 _iso_date(row.get("date")), identifier))
    return google, youtube


def _section(title: str, coverage: str, cards: list[_Card]) -> str:
    parts = [f"<section><h2>{escape(title)}</h2><p>{escape(coverage)}</p>"]
    groups: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for card in cards:
        groups[(card.action, card.label)][card.evidence_id].add(card.date)
    if not groups:
        parts.append("<p>No eligible cards in this snapshot. Coverage is unknown.</p>")
    for (action, label), evidence in sorted(groups.items()):
        known_dates = {key: next(iter(dates - {''})) if len(dates - {''}) == 1 else ""
                       for key, dates in evidence.items()}
        dates = sorted({when for when in known_dates.values() if when})
        span = "Dates unknown"
        if dates:
            span = dates[0] if dates[0] == dates[-1] else f"{dates[0]} to {dates[-1]}"
        total = len(evidence)
        parts.append(f"<details><summary>{escape(action)} · {escape(label)} · "
                     f"{total} {'record' if total == 1 else 'records'} · {escape(span)}</summary><ul>")
        for key, when in sorted(known_dates.items(), key=lambda item: (item[1], item[0])):
            parts.append(f"<li>{escape(when or 'Date unknown')} · <code>{escape(key)}</code></li>")
        parts.append("</ul></details>")
    parts.append("</section>")
    return "".join(parts)


def render_local(records: list[dict], expanded: dict) -> str:
    """Return private HTML from authorized local rows and the approved SQL projection.

    The caller supplies current, owner-authorized data. The YouTube projection
    must already apply the provider's 30-day collection window and topic rules.
    This function has no I/O, external resources, synthesis, or source fusion.
    """
    google, youtube = _projected_cards(expanded)
    records = _rows(records)
    google += _calendar_cards(records, "google_calendar")
    return "\n".join((
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'">',
        '<meta name="robots" content="noindex,nofollow">',
        "<style>body{margin:0;background:#f6f5ef;color:#192e28;font:16px/1.6 system-ui}"
        "main{max-width:860px;margin:auto;padding:5vw}h1,h2{font-family:Georgia,serif}"
        "h1{font-size:2.3rem;line-height:1.12}h2{margin:0}section{margin:24px 0;padding:24px;"
        "background:white;border:1px solid #dbdfd8;border-radius:16px}summary{cursor:pointer;"
        "padding:13px 0;border-top:1px solid #e1e7df}code{overflow-wrap:anywhere}p{color:#445950}"
        "li{margin:6px 0}li::marker{color:#63967d}</style>",
        "<title>Written private source appendix</title></head><body><main>",
        "<h1>Written private source appendix</h1>",
        "<p>Owner-only snapshot. Each section describes its own records. "
        "Calendar entries describe scheduled journeys and bookings. Attendance and travel completion are unknown. Mirrored calendar entries do not establish additional trips. These records stayed outside the model and its evaluation.</p>",
        _section("Apple Calendar", "Eligible structured receipts and grouped flight journeys.",
                 _calendar_cards(records, _CALENDARS[0])),
        _section("Outlook Calendar", "Eligible structured booking receipts. "
                 "Coverage depends on whether the connector supplied booking fields.",
                 _calendar_cards(records + _rows(expanded.get("outlook")), _CALENDARS[1])),
        _section("Google Calendar", "Eligible booking categories and structured scheduled flight journeys.", google),
        _section("YouTube", "Provider-reported topics in the 30-day collection snapshot. "
                 "Counts describe each recorded action separately. One record can carry several topics.", youtube),
        "</main></body></html>",
    ))
