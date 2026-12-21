import re
import unittest

from written_ontology.sol_local import render_local


def event(title, identifier, source="apple_calendar", **extra):
    return {
        "source": source,
        "data_type": "event",
        "item_id": identifier,
        "name": title,
        "extra": {"cal_type": "local", "start": "2030-03-02T10:00:00Z", **extra},
    }


class LocalAppendixTests(unittest.TestCase):
    def test_calendar_routes_and_receipts_are_grouped_and_sanitized(self):
        first = event(
            "FLIGHT to LAX (AA 101)", "raw-flight-1", origin_code="STL",
            end="2030-03-02T14:00:00Z", reservation_id="raw-reservation",
        )
        second = event(
            "FLIGHT to SEA (AA 102)", "raw-flight-2", origin_code="LAX",
            start="2030-03-02T16:00:00Z", end="2030-03-02T19:00:00Z",
            reservation_id="raw-reservation",
        )
        trip_home = event(
            "FLIGHT to STL (AA 103)", "raw-flight-3", origin_code="SEA",
            start="2030-03-14T16:00:00Z", end="2030-03-14T22:00:00Z",
        )
        ticket = event(
            "Ticket: Concert <script>privateMark()</script>", "raw-booking", booked="1",
            url="https://www.ticketmaster.com/private?address=neverprint",
        )
        records = [ticket, first, trip_home, second, {**first, "item_id": "raw-copy"}]
        result = render_local(records, {})
        self.assertEqual(result, render_local(list(reversed(records)), {}))
        self.assertIn("Scheduled flight journey · Seattle · 1 record · 2030-03", result)
        self.assertIn("Booking recorded · Concert · 1 record · 2030-03", result)
        for private in ("Los Angeles", "St. Louis", "AA101", "AA 101", "raw-", "privateMark", "neverprint", "<script>"):
            self.assertNotIn(private, result)
        self.assertEqual(len(set(re.findall(r"<code>(local-[a-f0-9]{24})</code>", result))), 2)

    def test_calendar_ignores_common_ineligible_shapes(self):
        records = [
            event("Concert", "google-mirror", booked="1", provider="Google"),
            event("Concert", "cancelled", booked="1", cancelled=True),
            event("Concert", "recurring", booked="1", recurring="yes"),
            event("Concert", "subscribed", booked="1", calendar_id="blocked"),
            event("Concert", "declined", booked="1", attendee_status="declined"),
            event("Ticket: Health clinic concert", "sensitive", booked="1"),
            event("Ticket: Work concert", "work", booked="1"),
            event("Concert", "unconfirmed"),
            event("Concert", "flagged", booked="1", markedRemoved=True),
            {**event("Concert", "synthetic", booked="1"), "synthetic": True},
            {"source": "apple_calendar", "data_type": "calendar", "name": "regular", "item_id": "blocked"},
            {"source": "apple_calendar", "data_type": "calendar", "name": "holiday", "item_id": "blocked"},
        ]
        self.assertNotIn("<details>", render_local(records, {}))

    def test_outlook_requires_booking_artifact_and_google_uses_controlled_projection(self):
        expanded = {
            "outlook": [
                event("Concert", "raw-plain", "outlook_calendar"),
                event("Ticket: Concert", "unowned-subject", "outlook_calendar", booked="1"),
                event("Ticket: Concert", "raw-booked", "outlook_calendar",
                      booked="1", user_owned_booking_artifact=True),
            ],
            "google_bookings": [
                {"label": "Concert booking", "date": "2030-04", "evidence_id": "GC-0123456789abcdef"},
                {"label": "Concert booking", "date": "2030-05", "evidence_id": "GC-0223456789abcdef"},
                {"label": "Concert booking", "date": "2030-06", "evidence_id": "GC-0323456789abcdef",
                 "removed_at": "2030-07"},
                {"label": "Dining reservation", "date": "2030-99", "evidence_id": "GC-1123456789abcdef"},
                {"label": "<script>unknown()</script>", "date": "2030-04", "evidence_id": "GC-1123456789abcdef"},
            ],
        }
        result = render_local([], expanded)
        self.assertIn("Booking recorded · Concert · 1 record · 2030-03", result)
        self.assertIn("Booking recorded · Concert booking · 2 records · 2030-04 to 2030-05", result)
        for private in ("raw-", "unowned-subject", "GC-", "2030-06", "Dining reservation", "unknown()", "<script>"):
            self.assertNotIn(private, result)

    def test_youtube_groups_only_approved_topics_by_separate_actions(self):
        first = {"action": "liked_video", "label": "Film", "evidence_id": "YT-0123456789abcdef",
                 "date": "2030-03-02", "name": "private title", "item": "raw-provider-id"}
        saved = {**first, "action": "playlist_item", "evidence_id": "YT-1123456789abcdef",
                 "date": "2030-03-04"}
        subscribed = {**first, "action": "subscription", "evidence_id": "YT-2123456789abcdef",
                      "date": "<img src='tracker'>"}
        second_like = {**first, "evidence_id": "YT-3123456789abcdef", "date": "2030-03-08"}
        result = render_local([], {"youtube": [
            first, first, second_like, saved, subscribed,
            {**first, "action": "watched_video"},
            {**first, "label": "Health"},
            {**first, "label": "Custom category"},
            {**first, "evidence_id": "raw-provider-id"},
        ]})
        self.assertIn("Liked video · Film · 2 records · 2030-03-02 to 2030-03-08", result)
        self.assertIn("Playlist addition · Film · 1 record · 2030-03-04", result)
        self.assertIn("Subscription · Film · 1 record · Dates unknown", result)
        for private in ("private title", "raw-provider-id", "Health", "Custom category", "YT-", "<img"):
            self.assertNotIn(private, result)

    def test_empty_snapshot_reports_unknown_coverage(self):
        result = render_local([], {})
        for source in ("Apple Calendar", "Outlook Calendar", "Google Calendar", "YouTube"):
            self.assertIn(f"<h2>{source}</h2>", result)
        self.assertEqual(result.count("Coverage is unknown."), 4)
        self.assertNotIn("<details>", result)
