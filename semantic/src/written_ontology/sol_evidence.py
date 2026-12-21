"""Minimize an owner-authorized Supabase export for an isolated private evaluation."""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata
from collections import Counter, defaultdict

CALENDARS = frozenset({"apple_calendar", "outlook_calendar"})
SOURCES = CALENDARS | {"apple_music", "amazon", "steam", "prime_video", "duolingo", "photos"}
PERSONAL = frozenset({"personal_youtube", "personal_x", "personal_calendar", "personal_photos"})
_PRIVATE = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b\d{3}-\d{2,3}-\d{4}\b|https?://|"
    r"\b(?:pharmacy|prescription|medications?|diagnos[ei]s|insulin|disease|contraceptive|condoms?|"
    r"pregnanc(?:y|ies)|fertility|abortion|HIV|cancer|surgery|mental health|testosterone|biometric|"
    r"personalized|personalised|custom engraving|engraved name|gift recipient|bank account|social security)\b",
    re.I,
)


def purchase_order(source, item_id, title, extra):
    """Return the upstream order reference; a product key alone carries no order identity."""
    explicit = extra.get("order")
    if type(explicit) is int and explicit > 0:
        explicit = str(explicit)
    explicit = explicit.strip() if isinstance(explicit, str) else ""
    embedded = None
    if source == "amazon" and isinstance(item_id, str):
        prefix, sep, product = item_id.partition("|")
        # The Amazon distiller writes order|ASIN (or order|title). When it has
        # no order it writes ASIN|date or title|date, which cannot group purchases.
        if sep and re.fullmatch(r"(?:[0-9]{3}|D[0-9]{2})-[0-9]{7}-[0-9]{7}", prefix):
            asin = re.fullmatch(r"[A-Z0-9]{10}", product) and product == extra.get("asin", product)
            if asin or (product and product == title):
                embedded = prefix
    if embedded and explicit and embedded != explicit:
        return None
    return explicit or embedded


def _clean(value):
    if not isinstance(value, str):
        return ""
    value = " ".join(unicodedata.normalize("NFC", value).split())
    return "" if _PRIVATE.search(value) or len(value) > 500 else value


def _month(value):
    if isinstance(value, str) and re.match(r"^\d{4}-(0[1-9]|1[0-2])(?:-|$)", value):
        return value[:7]
    return None


def _excluded(obj):
    return "removed_by_user" in obj or any(str(obj.get(k, False)).casefold() not in {"false", "0", "none", ""}
               for k in ("is_synthetic", "synthetic", "excluded", "removed_at", "excluded_at", "revoked_at")) or (
        obj.get("lifecycle_state", "active") != "active"
    )


def prepare(snapshot, grants, key: bytes, *, photo_vocabulary=None, personal_calendar=None,
            full_context=False):
    """Form private evidence from active Written sources and separately parsed personal receipts."""
    if type(full_context) is not bool:
        raise ValueError("Expected an explicit Boolean calendar context option")
    if len(key) < 16:
        raise ValueError("An owner-specific key is required")
    # A mapping containing inactive connection objects must never be treated
    # like the trusted export's list of active source names.
    if (not isinstance(snapshot, dict) or not isinstance(grants, dict)
            or not isinstance(snapshot.get("connections"), list)
            or not all(isinstance(c, str) for c in snapshot["connections"])
            or _excluded(snapshot) or _excluded(grants)):
        raise ValueError("Expected an active owner export and source grants")
    allowed = {s for s in SOURCES if s in snapshot["connections"] and
               grants.get(s) == "owner_private_sol"}
    device_labels = grants.get("photos") == "owner_device_labels_sol" and "photos" in snapshot["connections"]
    if device_labels:
        allowed.add("photos")
    expanded = {s for s in CALENDARS if full_context and s in snapshot["connections"]
                and grants.get(s) == "owner_calendar_context_sol"}
    allowed.update(expanded)
    # Calendar rows (including the original semicolon-formatted extras) use
    # their own gate, which needs both eligible and excluded parent calendars.
    non_calendars = allowed - CALENDARS
    rows = [r for r in snapshot["records"] if r["source"] in non_calendars and
            not _excluded(r) and not _excluded(r.get("extra") or {})]
    ratings = {r["item_id"] for r in rows if r["source"] == "apple_music" and
               r["data_type"] == "rating" and r["detail"] == "liked" and
               str(r["extra"].get("value")) == "1"}
    cards, buckets = {}, defaultdict(list)

    def opaque(*parts):
        return hmac.new(key, "\x1f".join(parts).encode(), hashlib.sha256).hexdigest()

    def add(action, context, item, group, when=None, episode=None):
        eid = "E" + opaque(source, action, item, episode or "")[:9]
        if eid in cards:
            return
        family = "calendar" if source in CALENDARS or source == "personal_calendar" else source
        event = "V" + opaque(family, episode)[:12] if episode else None
        cards[eid] = dict(id=eid, source=source, action=action, context=context, date=when, event=event)
        buckets[(source, opaque(source, group.casefold()))].append(eid)

    # The standard grant remains receipt-only. Broader text requires an
    # independently supplied calendar grant and the explicit internal mode.
    from .sol_local import _calendar_cards
    from .sol_calendar_context import contextual_events, receipt_records
    calendars = {name: [r for r in snapshot["records"] if r["source"] == name]
                 for name in CALENDARS & allowed}
    if personal_calendar is not None:
        calendars["personal_calendar"] = personal_calendar
        if full_context:
            expanded.add("personal_calendar")
    calendar_counts = {}
    if expanded:
        events, calendar_counts = contextual_events({s: calendars.pop(s) for s in expanded}, snapshot["at"])
        for source, action, context, day, lineage, episode in events:
            add(action, context, lineage, episode, day, episode)
    for source, records in sorted(calendars.items()):
        for c in _calendar_cards(receipt_records(records, source), source, as_of=snapshot["at"]):
            add(c.action, c.label, c.evidence_id, c.episode, c.date, c.episode)

    for r in rows:
        source, kind, extra = r["source"], r["data_type"], r.get("extra") or {}
        title = _clean(r.get("name"))
        if not title:
            continue
        if source == "apple_music" and kind in {"library_song", "recently_played"}:
            creator = _clean(r.get("creator"))
            catalog = str(extra.get("catalog_id"))
            if not creator or not re.fullmatch(r"\d{5,20}", catalog):
                continue
            fields = [("Title", title), ("Credit", creator), ("Album", _clean(extra.get("album"))),
                      ("Composer", _clean(extra.get("composer"))), ("Tags", _clean(extra.get("genres")))]
            context = " · ".join(f"{k}={v}" for k, v in fields if v)
            item = str(extra.get("isrc") or catalog)
            add("Library track" if kind == "library_song" else "Recently played",
                context, item, creator, _month(extra.get("last_played" if kind == "recently_played" else "date_added")))
            if r["item_id"] in ratings:
                add("Explicit like", context, item, creator)
        elif source == "amazon" and kind == "purchased_product":
            order, sep, asin = r["item_id"].partition("|")
            if (sep and re.fullmatch(r"[0-9-]{12,22}", order) and re.fullmatch(r"[A-Z0-9]{10}", asin)
                    and asin == extra.get("asin", asin)):
                add("Ordered", title, asin, order, _month(extra.get("ordered")), order)
        elif source == "photos" and kind in {"photo_label", "photo_animal"}:
            safe = (photo_vocabulary or {}).get(title.casefold())
            if device_labels:
                # Only machine labels from the structured PhotosDistiller tally. No album text.
                if (title != str(r.get("item_id", "")).replace("_", " ") or
                        not re.fullmatch(r"[\w /'(),-]{1,90}", title) or
                        not re.fullmatch(r"[1-9]\d{0,5}", str(extra.get("photos", "")))):
                    continue
                safe = title
            if safe:
                dates = list(dict.fromkeys(filter(None, (_month(extra.get(k)) for k in ("first", "last")))))
                context = f"{safe} · {extra['photos']} images" if device_labels else safe
                add("On-device aggregate image label", context, safe, safe, " to ".join(dates) or None)
        elif source == "duolingo" and kind == "course":
            xp = str(extra.get("xp", ""))
            active = r.get("detail", "").casefold().split(" · ")[-1] == "active"
            add("Active course" if active else "Course in account",
                title + (f" · {xp} XP" if xp.isdecimal() else ""), title, title)
        elif source == "steam" and kind == "owned_game":
            minutes = str(extra.get("playtime_forever", ""))
            add("Owned game", title + (f" · {minutes} logged minutes" if minutes.isdecimal() else ""),
                r["item_id"], title)
        elif source == "prime_video" and kind == "watchlist":
            add("Watchlist entry", title, r["item_id"], title)

    counts = Counter(c["source"] for c in cards.values())
    coverage = {s: f"{counts[s]} eligible cards" if counts[s] else "Unknown or unavailable" for s in SOURCES}
    coverage.update({
        "Apple Music scope": "Catalog-linked tracks, recent plays and verified likes. Album and artist text are context. Library membership does not establish play frequency.",
        "Photos scope": "Written supplies aggregate device labels only. Counts are images, not independent events. No tester image files.",
        "Calendar scope": "Past scheduled receipts only. Scheduling or booking does not prove attendance. Calendars can mirror each other.",
        "Other sources": "Written API imports from Google and X, HealthKit, the personal reference and previous inferences are excluded.",
    })
    if personal_calendar is not None:
        coverage["personal_calendar"] = f"{counts['personal_calendar']} personal calendar receipt cards"
    if expanded:
        coverage["Calendar scope"] = (
            "Owner-only schedule context. Activities can be invitations or future plans. "
            "Attendance, enthusiasm and recurrence are not established by a schedule."
        )
        for source, stats in calendar_counts.items():
            omitted = [f"{n} {k}" for k, n in sorted(stats.items()) if k != "admitted"]
            coverage[source] = " · ".join([f"{counts[source]} unique schedule cards", *omitted])
    return list(cards.values()), [sorted(v) for _, v in sorted(buckets.items())], coverage

