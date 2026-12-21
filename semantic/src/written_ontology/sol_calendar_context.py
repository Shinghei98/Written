"""Contextual calendar evidence for the explicitly opted-in internal owner run.

This is separate from public Memories and ontology promotion. Calendar text is
untrusted. The output stays private and never grants an attendance predicate.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import unescape
import re
import unicodedata

from .calendar_semantics import CalendarDisposition as Disposition
from .calendar_semantics import _PERSONAL_RE, _PERSON_POSSESSIVE_EVENT_RE, _SENSITIVE_RE
from .export_adapter import _default_calendar_classifier
from .normalize import normalize_text, stable_hash
from .sol_evidence import _excluded
from .sol_ical import _RULE_PART, _context
from .sol_local import _apple_supported, _eligible, _extra, _flag
from .sol_personal import _CONTACT


def _field(value):
    """Preserve multilingual event text while withholding links and credential fragments."""
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", unescape(value))
    value = _CONTACT.sub(" ", value)
    value = re.sub(r"(?i)\b(?:confirmation|reservation|booking|meeting|ticket|order|access)\s*"
                   r"(?:id|code|number|no\.?|ref(?:erence)?|#)\s*[:=#-]?\s*\S+", " ", value)
    return _context(" ".join(value.split()), ())


def _timestamp(value):
    try:
        when = datetime.fromisoformat(value)
        return when.astimezone(timezone.utc) if when.tzinfo else when
    except (ValueError, TypeError, OverflowError):
        return None


def _blocked(row, extra, classifier, *, first_party=False):
    """A positive field on an event cannot override a negative on its calendar."""
    if not _eligible(row, extra):
        return "inactive or excluded"
    for scope in (row, extra):
        if _excluded(scope) or scope.get("deleted_at") or any(_flag(scope.get(k)) for k in (
                "cancelled", "canceled", "attendee_declined", "shared_third_party", "subscribed",
                "deleted", "is_deleted", "declined", "revoked")):
            return "inactive or excluded"
        if not first_party and any(re.search(r"google|gmail", str(scope.get(k, "")), re.I)
               for k in ("origin", "provider", "account", "source", "account_type")):
            return "unverified or restricted origin"
        if any(str(scope.get(k, "")).strip().casefold() in {
                "private", "personal", "confidential", "cancelled", "canceled", "declined",
                "deleted", "removed", "excluded", "revoked", "synthetic"}
               for k in ("class", "sensitivity", "privacy", "status", "attendee_status")):
            return "private or declined"
        # The classifier can return EXCLUDED_WORK before checking ownership.
        if classifier._ownership_state(scope, {}, None)[0] == "negative":
            return "negative ownership"
    return None


def _events(records, source, classifier, counts, *, first_party=False, internal=False):
    def blocked(row, extra):
        if not internal:
            return _blocked(row, extra, classifier, first_party=first_party)
        # Private evaluation may use the participant's personal and synced
        # calendars. A removed parent still withdraws all its child records.
        if not _eligible(row, extra) or any(_excluded(scope) for scope in (row, extra)):
            return "inactive or excluded"
        return None

    containers = defaultdict(list)
    for row in records:
        if row.get("source") == source and row.get("data_type") == "calendar":
            parent = {**row, "extra": _extra(row)}
            refs = {normalize_text(str(scope.get(k) or "")) for scope in (row, parent["extra"])
                    for k in ("item_id", "name", "calendar_id", "calendar_name")}
            for ref in refs:
                if ref:
                    containers[ref].append(parent)
    for row in records:
        if row.get("source") != source or row.get("data_type") != "event":
            continue
        extra = _extra(row)
        if reason := blocked(row, extra):
            counts[reason] += 1
            continue
        if source == "apple_calendar" and not internal:
            if first_party and _apple_supported(extra):
                continue  # already handled by the model-facing calendar adapter
            if not first_party and not _apple_supported(extra):
                counts["unverified or restricted origin"] += 1
                continue
        # A stale ID must not hide a matching excluded calendar name, or vice versa.
        refs = {normalize_text(str(scope.get(k) or "")) for scope in (row, extra)
                for k in ("calendar_id", "calendar", "calendar_name")}
        parents = list({id(p): p for ref in sorted(refs) for p in containers.get(ref, ())}.values())
        if (not internal and classifier._calendar_is_excluded(None, extra)) or any(
                blocked(p, p["extra"])
                or (not internal and classifier._calendar_is_excluded(p, extra))
                for p in parents):
            counts["excluded calendar"] += 1
            continue
        yield row, extra, parents


def receipt_records(records, source):
    """Apply the same exclusions while keeping the original receipt-only classifier."""
    classifier = _default_calendar_classifier()
    parents = [row for row in records if row.get("data_type") == "calendar"]
    return parents + [r for r, _, _ in _events(records, source, classifier, Counter())]


def contextual_events(calendars, at):
    """Classify structured receipts, preserve other valid schedule evidence, and count exclusions."""
    return _classify(calendars, at, first_party=False)


def first_party_events(calendars, at):
    """For the owner's live Written view only. Never serialize these rows to model inputs."""
    return _classify(calendars, at, first_party=True)


def internal_events(calendars, at):
    """One participant's connected calendars, classified together to group mirrors."""
    return _classify(calendars, at, first_party=False, internal=True)


def _classify(calendars, at, *, first_party, internal=False):
    classifier = _default_calendar_classifier()
    cutoff = _timestamp(at)
    if cutoff is None:
        raise ValueError("Expected an ISO snapshot date")
    coverage = defaultdict(Counter)
    pending, flights, activities = [], [], []
    booking_for = {}
    origins = ({"google_calendar", "apple_calendar"} if first_party
               else {"apple_calendar", "outlook_calendar", "personal_calendar"})
    field = _field
    if internal:
        from .sol_standalone import text
        field = text
        origins = {"google_calendar", "apple_calendar", "outlook_calendar"}
    for source, records in sorted(calendars.items()):
        if source not in origins:
            raise ValueError("Wrong calendar origin")
        counts = coverage[source]
        for row, extra, parents in _events(records, source, classifier, counts,
                                           first_party=first_party, internal=internal):
            # The booking classifier sees only title and detail. Check every
            # additional field before making it available as schedule context.
            raw_context = " ".join(str(x or "") for x in (
                row.get("name"), row.get("detail"), extra.get("location"),
                extra.get("categories"), extra.get("notes")))
            raw_context = unicodedata.normalize("NFKC", unescape(raw_context))
            if not internal and any(pattern.search(raw_context) for pattern in (
                    _SENSITIVE_RE, _PERSONAL_RE, _PERSON_POSSESSIVE_EVENT_RE)):
                counts["protected context"] += 1
                continue
            title = field(row.get("name"))
            start = _timestamp(extra.get("start"))
            if not internal and (not title or not start):
                counts["missing or withheld title or time"] += 1
                continue
            flags = {str(v).casefold() for v in (extra.get("status"), extra.get("attendee_status"),
                                                  row.get("status"))}
            cancelled = bool(flags & {"cancelled", "canceled"}) or any(
                _flag(scope.get(k)) for scope in (row, extra) for k in ("cancelled", "canceled"))
            declined = "declined" in flags or any(
                _flag(scope.get(k)) for scope in (row, extra) for k in ("declined", "attendee_declined"))
            try:
                decisions = [classifier.classify({**row, "extra": extra}, calendar_metadata=p)
                             for p in (parents or [None]) if title and start and not (cancelled or declined)]
            except (ValueError, OverflowError):
                if not internal:
                    counts["unreadable event"] += 1
                    continue
                decisions = []
            if not internal and any(d.disposition not in {Disposition.EXCLUDED_WORK, Disposition.EXCLUDED_UNKNOWN,
                                         Disposition.FLIGHT_SEGMENT, Disposition.BOOKED_ACTIVITY}
                   for d in decisions):
                counts["protected context"] += 1
                continue
            decision = decisions[0] if decisions else None
            # Work and unrecognized subjects remain schedule observations. They
            # never receive a booking classification just for passing this filter.
            flight = decision.flight_segment if decision else None
            booked = decision.booked_activity if decision else None
            if flight:
                flights.append(flight)
            if booked:
                activities.append(booked)
            action = "Scheduled flight leg" if flight else "Booking recorded" if booked else "Scheduled entry"
            all_day = _flag(extra.get("all_day")) or len(extra.get("start", "")) == 10
            recurring = _flag(extra.get("recurring")) or bool(extra.get("rrule"))
            day = start.date().isoformat() if start else None
            future = start and (start > cutoff if start.tzinfo and cutoff.tzinfo else start.date() > cutoff.date())
            fields = [title] if title else []
            if start and not all_day and not extra.get("tz_unresolved"):
                fields.append("Start=" + start.isoformat(timespec="minutes"))
            if end := _timestamp(extra.get("end")):
                if not extra.get("tz_unresolved"):
                    fields.append("End=" + (end.date().isoformat() if all_day else end.isoformat(timespec="minutes")))
            if all_day:
                fields.append("All day")
            if recurring:
                fields.append("Recurring series; occurrence count unknown")
            if extra.get("tz_unresolved"):
                fields.append("Time zone unknown")
            if future:
                action = "Future plan"
            if internal:
                if not title:
                    fields.append("No readable event title")
                if not start:
                    action = "Undated calendar entry"
                if cancelled or declined:
                    action = "Cancelled entry" if cancelled else "Declined invitation"
                if _flag(extra.get("subscribed")) or _flag(extra.get("shared_third_party")):
                    fields.append("Shared calendar, participation unknown")
                for name in ("calendar_name", "calendar", "time_zone", "timezone", "status", "attendee_status"):
                    if value := field(extra.get(name)):
                        fields.append(name + "=" + value)
                if not title and not any(field(v) for v in (row.get("detail"), extra.get("location"),
                                                           extra.get("notes"), extra.get("categories"))):
                    if not start:
                        counts["no event description or time"] += 1
                        continue
                    if not (cancelled or declined or future):
                        action = "Calendar time block"
            if extra.get("status", "").casefold() == "tentative":
                fields.append("Tentative")
            if _flag(extra.get("invited")):
                fields.append("Invitation, acceptance unknown")
            if _flag(extra.get("booked")) and not (flight or booked):
                fields.append("Booking marker, vendor unverified")
            if extra.get("show_as", "").casefold() in {"free", "tentative", "busy", "oof", "workingelsewhere"}:
                fields.append("Availability=" + extra["show_as"].casefold())
            for label, raw in (
                ("Description" if source == "personal_calendar" else "Place", row.get("detail")),
                ("Location", extra.get("location")), ("Categories", extra.get("categories")),
                ("Notes", extra.get("notes")),
            ):
                if value := field(raw):
                    fields.append(f"{label}={value}")
            rule = extra.get("rrule", "").upper()
            if recurring and len(rule) <= 256 and all(_RULE_PART.fullmatch(s) for s in rule.split(";")):
                fields.append("Recurrence=" + rule)
            # Match mirrored records independently of which connector provided
            # richer fields. Raw title and exact time are not used as identifiers.
            moment = (day if all_day else start.isoformat()) if start else "unknown"
            lineage = stable_hash("schedule", normalize_text(title or raw_context), moment)
            if booked:
                booking_for[lineage] = booked.lineage_id
            pending.append((source, action, " · ".join(fields), day, lineage, flight))
            counts["admitted"] += 1

    journey_for = {}
    for trip in classifier.build_journeys(flights, booked_activities=activities):
        for leg in trip.segments:
            journey_for[leg.lineage_id] = (trip.round_trip_group_id or trip.journey_id, trip.terminal_label)
    results = []
    for source, action, context, day, lineage, flight in pending:
        # Use the same episode namespace as sol_local._card for receipts.
        # A connector's grant changes the context, never the event count.
        receipt_key = booking_for.get(lineage)
        if flight and flight.lineage_id in journey_for:
            receipt_key, terminal = journey_for[flight.lineage_id]
            context += " · Journey terminal=" + terminal
        episode = stable_hash("written-calendar-episode", receipt_key) if receipt_key else lineage
        results.append((source, action, context, day, lineage, episode))
    return results, dict(coverage)

