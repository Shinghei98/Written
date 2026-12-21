"""Read an independently supplied, original personal iCalendar export locally."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from html import unescape
from unicodedata import normalize
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .sol_personal import _text


def _timestamp(line, *, full_context=False):
    header, value = line
    if full_context:
        # Preserve a floating wall time or date. Never invent a UTC offset.
        if re.fullmatch(r"\d{8}", value):
            return date.fromisoformat(value).isoformat()
        if not re.fullmatch(r"\d{8}T\d{6}(?:Z|[+-]\d{2}:?\d{2})?", value):
            raise ValueError("Invalid event time")
        if not re.search(r";TZID=", header, re.I):
            instant = datetime.fromisoformat(value)
            return (instant.astimezone(timezone.utc) if instant.tzinfo else instant).isoformat()
        if len(value) != 15:
            raise ValueError("Conflicting timezone information")
        header = re.sub(r';TZID="?([^";]+)"?', r';TZID=\1', header, flags=re.I)
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat()
    tzid = re.search(r"(?:^|;)TZID=([A-Za-z0-9_+/-]+)(?:;|$)", header)
    if not tzid:
        raise ValueError("Timezone is unknown")
    local = datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo(tzid[1]))
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError("Ambiguous time")
    return local.astimezone(timezone.utc).isoformat()


def read_calendar(folder, *, full_context=False):
    """Return local classifier inputs, or opt in to minimized personal schedule rows.

    Only the original owner-supplied calendar.ics belongs here. Neither variant
    is a model packet. The caller applies purpose, time and disclosure limits.
    """
    path = folder / "calendar.ics"
    if not path.exists():
        return None
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Expected an original local calendar.ics file")
    content = re.sub(r"\n[ \t]", "", path.read_text(encoding="utf-8-sig")).strip()
    if not content.startswith("BEGIN:VCALENDAR\n") or not content.endswith("\nEND:VCALENDAR"):
        raise ValueError("Invalid calendar export")
    if full_context:
        return _schedule(content)
    rows = []
    for event in re.findall(r"^BEGIN:VEVENT\n(.*?)^END:VEVENT$", content, re.M | re.S):
        fields = {}
        for line in event.splitlines():
            header, sep, value = line.partition(":")
            field = header.split(";", 1)[0].upper()
            if field in {"BEGIN", "END"}:
                continue
            if sep and field in {"DTSTART", "DTEND", "SUMMARY", "CLASS", "STATUS", "RRULE",
                                 "ATTENDEE", "RECURRENCE-ID", "URL", "ORGANIZER"}:
                if field in fields:
                    fields = {}
                    break
                fields[field] = (header, value)
        if (not {"SUMMARY", "DTSTART"} <= fields.keys()
                or {"ATTENDEE", "RRULE", "RECURRENCE-ID"} & fields.keys()
                or fields.get("CLASS", ("", "PUBLIC"))[1].upper() != "PUBLIC"
                or fields.get("STATUS", ("", "CONFIRMED"))[1].upper() != "CONFIRMED"):
            continue
        try:
            extra = {"start": _timestamp(fields["DTSTART"])}
            if "DTEND" in fields:
                extra["end"] = _timestamp(fields["DTEND"])
        except (ValueError, ZoneInfoNotFoundError):
            continue
        if "URL" in fields:
            extra["url"] = fields["URL"][1]
        rows.append(dict(source="personal_calendar", data_type="event", name=fields["SUMMARY"][1],
                         extra=extra))
    return rows


# Allow only these RRULE components. Never expand a schedule into evidence of
# multiple independent actions or pass arbitrary extension values to callers.
_RULE_PART = re.compile(
    r"FREQ=(?:SECONDLY|MINUTELY|HOURLY|DAILY|WEEKLY|MONTHLY|YEARLY)|"
    r"(?:COUNT|INTERVAL)=\d{1,6}|UNTIL=\d{8}(?:T\d{6}Z?)?|"
    r"(?:BYDAY|WKST)=(?:[+-]?\d{0,2}(?:MO|TU|WE|TH|FR|SA|SU),?)+|"
    r"BY(?:SECOND|MINUTE|HOUR|MONTHDAY|YEARDAY|WEEKNO|MONTH|SETPOS)=[+\d,-]+"
)
_SENSITIVE = re.compile(
    r"\b(?:contacts?|attendees?|organizers?|invitees?|pin|pwd|login|credentials?|"
    r"pass[\s_-]*(?:code|word|key)|(?:meeting|member|reservation|booking|access|door|entry|security|"
    r"confirmation|conference)[\s_-]*(?:code|id|number|reference|key)|"
    r"(?:code|confirmation|reservation|booking|voucher|wi-?fi)(?=\s*[:=#]|\s+\d))\b|"
    r"<[^>]*>|://|\b(?:mailto|tel|sms|geo|data|file):|密碼|密码|會議代碼|会议代码",
    re.I,
)
_BLOCKED = re.compile(
    r"(?:^|-)(?:CANCELED|CANCELLED|DECLINED|DELETED|REMOVED|REMOVED-BY-USER|"
    r"REVOKED|EXCLUDED|SYNTHETIC|SHARED-THIRD-PARTY|SUBSCRIBED)(?:-AT)?$"
)


def _excluded(key, header, value):
    key, value = key.replace("_", "-"), value.strip().upper()
    if key == "METHOD":
        return value == "CANCEL"
    if key == "ATTENDEE":
        # The owner cannot be identified safely from a standalone file.
        return bool(re.search(r';PARTSTAT="?DECLINED"?(?:;|$)', header, re.I))
    if key.endswith("PARTSTAT"):
        return value == "DECLINED"
    if key in {"STATUS", "X-STATUS"}:
        return value not in {"CONFIRMED", "TENTATIVE"}
    if key.endswith(("CLASS", "SENSITIVITY", "PRIVACY", "CALENDARSERVER-ACCESS")):
        return value not in {"PUBLIC", "NORMAL", "0"}
    if key.endswith("LIFECYCLE-STATE"):
        return value != "ACTIVE"
    return bool(_BLOCKED.search(key)) and value not in {"FALSE", "NO", "0"}


def _context(value, contacts):
    value = re.sub(r"\\([nN,;\\])", lambda m: "\n" if m[1] in "nN" else m[1], value)
    value = normalize("NFKC", unescape(value))
    if _SENSITIVE.search(value) or any(name in value.casefold() for name in contacts):
        return ""
    return _text(value)


def _schedule_event(properties):
    fields, categories, contacts = {}, [], set()
    for key, header, value in properties:
        if _excluded(key, header, value):
            return None
        if key in {"ATTENDEE", "ORGANIZER", "CONTACT"}:
            cn = re.search(r';CN=("[^"]*"|[^;]+)', header, re.I)
            if cn and cn[1].strip('"'):
                contacts.add(cn[1].strip('"').casefold())
            if key == "CONTACT" and value.strip():
                contacts.add(value.strip().casefold())
        elif key == "CATEGORIES":
            categories.extend(re.split(r"(?<!\\),", value))
        elif key in {"DTSTART", "DTEND", "SUMMARY", "TITLE", "LOCATION", "DESCRIPTION",
                     "RRULE", "RDATE", "RECURRENCE-ID", "STATUS"}:
            if key in fields and key != "RDATE":
                return None
            fields[key] = (header, value)
    if "DTSTART" not in fields:
        return None

    def clean(key):
        return _context(fields.get(key, ("", ""))[1], contacts)

    name = clean("SUMMARY" if "SUMMARY" in fields else "TITLE")
    if not name:
        return None
    try:
        extra = {label: _timestamp(fields[key], full_context=True)
                 for key, label in (("DTSTART", "start"), ("DTEND", "end"),
                                    ("RECURRENCE-ID", "recurrence_id")) if key in fields}
    except (ValueError, OverflowError, ZoneInfoNotFoundError, OSError):
        return None
    # Both endpoints must have the same precision. All aware times are in UTC.
    if "end" in extra and (len(extra["end"]) != len(extra["start"]) or extra["end"] <= extra["start"]):
        return None
    extra["all_day"] = len(extra["start"]) == 10
    extra["recurring"] = bool({"RRULE", "RDATE", "RECURRENCE-ID"} & fields.keys())
    if "RRULE" in fields:
        rule = fields["RRULE"][1].upper()
        if len(rule) <= 256 and all(_RULE_PART.fullmatch(part) for part in rule.split(";")):
            extra["rrule"] = rule
    if "STATUS" in fields:
        extra["status"] = fields["STATUS"][1].strip().lower()
    if location := clean("LOCATION"):
        extra["location"] = location
    if labels := [label for item in categories if (label := _context(item, contacts))]:
        extra["categories"] = list(dict.fromkeys(labels))
    return dict(source="personal_calendar", data_type="event", name=name,
                detail=clean("DESCRIPTION"), extra=extra)


def _schedule(content):
    """Read direct VEVENT properties only. In particular, ignore VALARM text."""
    stack, properties, rows = [], [], []
    for line in content.splitlines():
        # Quoted parameters such as CN="Doe: Pat" may themselves contain ':'.
        parts = re.fullmatch(r'((?:[^":]|"[^"]*")*):(.*)', line)
        if not parts:
            continue
        header, value = parts.groups()
        key = header.split(";", 1)[0].upper()
        if key == "BEGIN":
            stack.append(value.upper())
        elif key == "END":
            if not stack or stack[-1] != value.upper():
                raise ValueError("Invalid calendar structure")
            if stack == ["VCALENDAR", "VEVENT"]:
                if row := _schedule_event(properties):
                    rows.append(row)
                properties = []
            stack.pop()
        elif stack == ["VCALENDAR"] and _excluded(key, header, value):
            return []
        elif stack == ["VCALENDAR", "VEVENT"]:
            properties.append((key, header, value))
    if stack:
        raise ValueError("Invalid calendar structure")
    return rows

