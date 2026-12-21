"""Synthetic coverage for the broad internal calendar path."""

import json
from unittest import TestCase

from written_ontology.sol_evidence import prepare
from written_ontology.sol_pipeline import rank

KEY = b"invented owner key"
GRANT = "owner_calendar_context_sol"


def event(title, source="apple_calendar", **extra):
    data = {"start": "2026-04-03T10:00:00Z", "end": "2026-04-03T11:00:00Z",
            "cal_type": "local", "calendar": "invented desk", **extra}
    return dict(source=source, data_type="event", name=title, item_id="private-uid", extra=data)


def project(*rows, grant=GRANT, full=True, connections=None):
    sources = ["apple_calendar", "outlook_calendar"] if connections is None else connections
    snapshot = dict(at="2026-04-16T00:00:00Z", connections=sources, records=list(rows))
    return prepare(snapshot, dict.fromkeys(sources, grant), KEY, full_context=full)


class ContextTests(TestCase):
    def test_review_groups_actual_schedule_rows_and_escapes_text(self):
        from written_ontology.sol_report import render_schedule

        rows, _, _ = project(event("Drawing workshop"), event("Drawing workshop", "outlook_calendar"))
        rows[0]["context"] = "<script>untrusted</script>"
        view = render_schedule(rows + [dict(source="photos", context="separate source")])
        self.assertIn("Calendar records · 2", view)
        self.assertIn("Event groups · 1", view)
        self.assertEqual(view.count("<section>"), 1)
        self.assertEqual(view.count("<article "), 2)
        self.assertTrue(all(row["id"] in view for row in rows))
        self.assertIn("&lt;script&gt;", view)
        self.assertNotIn("<script>", view)
        self.assertNotIn("separate source", view)

    def test_explicit_opt_in_has_no_effect_on_standard_grant(self):
        row = event("Pottery studio introduction")
        self.assertFalse(project(row, grant="owner_private_sol")[0])
        self.assertFalse(project(row, full=False)[0])
        self.assertFalse(project(row, connections=[])[0])
        self.assertEqual(len(project(row)[0]), 1)
        for value in ("false", 1, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                project(row, full=value)

    def test_ineligible_snapshots_and_ambiguous_connections_fail_closed(self):
        snapshot = dict(at="2026-04-16", connections=["apple_calendar"], records=[event("Open studio")])
        for fields in ({"connections": "apple_calendar"},
                       {"connections": {"apple_calendar": {"excluded": True}}},
                       {"connections": ["apple_calendar", {"source": "apple_calendar", "revoked": True}]},
                       {"synthetic": True}, {"revoked_at": "2026-03-01"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                prepare(dict(snapshot, **fields), {"apple_calendar": GRANT}, KEY, full_context=True)

    def test_mixed_grants_keep_private_text_separate_and_count_receipts_once(self):
        for title, fields in (
            ("FLIGHT to SEA (AA 101)", {"end": "2026-04-03T14:00:00Z"}),
            ("Ticket: Pottery exhibition", {"url": "https://www.eventbrite.com/example"}),
        ):
            for expanded, standard in (("apple_calendar", "outlook_calendar"),
                                       ("outlook_calendar", "apple_calendar")):
                with self.subTest(title=title, expanded=expanded):
                    grants = {expanded: GRANT, standard: "owner_private_sol"}
                    records = [event(title, expanded, notes="Public studio information", **fields),
                               event(title, standard, notes="Withheld note", **fields),
                               event("Withheld appointment", standard),
                               event("Withheld import", "google_calendar")]
                    snapshot = dict(at="2026-04-16", connections=list(grants), records=records)
                    cards, _, _ = prepare(snapshot, grants, KEY, full_context=True)
                    self.assertCountEqual([card["source"] for card in cards], list(grants))
                    self.assertEqual(len({card["event"] for card in cards}), 1)
                    standard_card = next(c for c in cards if c["source"] == standard)
                    self.assertNotIn(title, standard_card["context"])
                    self.assertNotIn("Withheld", str(cards))
                    self.assertIn("Public studio information", str(cards))
                    index = {c["id"]: c for c in cards}
                    score = rank(dict(label="Recorded booking", confidence="supported", kind="experience",
                                      ids=list(index)), index, "2026-04")
                    self.assertEqual(score["event_count"], 1)

    def test_negative_flags_apply_to_each_event_and_parent_scope(self):
        for patch in ({"privacy": " Confidential "}, {"status": "declined "}, {"provider": "google"},
                      {"deleted": True}, {"deleted_at": "2026-04-12"}, {"status": "deleted"},
                      {"synthetic": "test"}, {"owner_is_user": "0"}, {"subscribed": True}):
            for on_parent in (False, True):
                for nested in (False, True):
                    with self.subTest(patch=patch, parent=on_parent, nested=nested):
                        row = event("FLIGHT to SEA (AA 101)", calendar_id="stale-id", owner_is_user="1")
                        parent = dict(source="apple_calendar", data_type="calendar", item_id="current-id",
                                      name="invented desk", extra={})
                        target = parent if on_parent else row
                        (target["extra"] if nested else target).update(patch)
                        for grant in (GRANT, "owner_private_sol"):
                            self.assertFalse(project(row, parent, grant=grant)[0])

    def test_distiller_extras_and_supplemental_context(self):
        row = event("Drawing workshop")
        row["extra"] = "cal_type=local;start=2026-04-03T10:00:00Z;notes=Bring pencils"
        card, = project(row)[0]
        self.assertIn("Bring pencils", card["context"])
        row["extra"] += ";status=declined"
        self.assertFalse(project(row)[0])
        for fields in ({"notes": "Election voting"}, {"location": "Dental clinic"},
                       {"categories": "Wedding"}):
            self.assertFalse(project(event("Team meeting", **fields))[0])
        cards, _, _ = project(event("Team meeting", notes="PIN 1234", location="Door code 9876",
                                   rrule="FREQ=DAILY;PASSWORD=ABCDE"))
        self.assertEqual(len(cards), 1)
        for token in ("1234", "9876", "ABCDE"):
            self.assertNotIn(token, cards[0]["context"])

    def test_multilingual_ordinary_tasks_and_recurrence(self):
        rows = [event("陶藝工作坊", recurring="1", notes="Bring clay", all_day=True),
                event("Robotics seminar", "outlook_calendar", categories="Lecture", invited=True),
                event("Tentative printmaking", status="tentative", start="2026-04-18T08:00:00Z",
                      end="2026-04-18T10:00:00Z")]
        cards, groups, coverage = project(*rows)
        self.assertCountEqual([x["action"] for x in cards], ["Scheduled entry", "Scheduled entry", "Future plan"])
        self.assertEqual(len(cards), 3)
        text = str(cards)
        for v in ("陶藝工作坊", "Recurring series", "Invitation", "Lecture", "Tentative", "Bring clay"):
            self.assertIn(v, text)
        self.assertNotIn("private-uid", text)

    def test_unauthorized_origins_and_protected_context(self):
        rows = [event("Woven baskets", **patch) for patch in (
            {"account":"Google"}, {"origin":"gmail"}, {"source":"google_calendar"},
            {"cal_type":"caldav"}, {"sensitivity":"confidential"}, {"status":"cancelled"},
            {"attendee_declined":"1"}, {"removed_by_user":"1"}, {"synthetic": True},
            {"shared_third_party":"true"}, {"lifecycle_state":"excluded"}, {"revoked_at":"2025-12-01"},
            {"source":"health"}, {"source":"personal_calendar"}, {"source":"youtube"},
        )]
        self.assertEqual(project(*rows, connections=["apple_calendar","google_calendar","health",
                                                    "youtube","personal_calendar"])[0], [])
        self.assertFalse(project(event("Woven baskets"), dict(source="apple_calendar", data_type="calendar",
                         name="invented desk", extra={"subscribed": "1"}))[0])

    def test_contact_fields_and_links_do_not_leave(self):
        row = event("Lecture on maps", notes="https://example.org?key=secret",
                    organizer="person@example.org", attendees="private contacts", url="https://x.example.org")
        row["creator"] = "private organizer"
        cards, _, _ = project(row)
        self.assertEqual(len(cards), 1)
        for token in ["example.org", "private", "secret", "invented desk"]:
            self.assertNotIn(token, json.dumps(cards))

    def test_work_title_cannot_bypass_negative_ownership(self):
        self.assertFalse(project(event("Team meeting", owner_is_user="0"))[0])
        parent = dict(source="apple_calendar", data_type="calendar", name="invented desk",
                      extra={"calendar_owner_is_user": "0"})
        self.assertFalse(project(event("Team meeting"), parent)[0])

    def test_mirrors_timezones_and_flight_legs_are_single_events(self):
        rows = [event("Drawing workshop"), event("Drawing workshop", "outlook_calendar",
                start="2026-04-03T12:00:00+02:00", end="2026-04-03T13:00:00+02:00")]
        cards, _, _ = project(*rows)
        self.assertEqual(len(cards), 2)
        self.assertEqual(len({card["event"] for card in cards}), 1)
        flights = [event("FLIGHT to LAX (AA 101)", origin_code="STL", end="2026-04-03T14:00:00Z"),
                   event("FLIGHT to SEA (AA 102)", origin_code="LAX",
                         start="2026-04-03T15:30:00Z", end="2026-04-03T18:00:00Z")]
        cards, _, _ = project(*flights)
        self.assertEqual(len(cards), 2)
        self.assertTrue(all("Journey terminal=Seattle" in c["context"] for c in cards))
        index = {c["id"]: c for c in cards}
        score = rank(dict(label="Scheduled journey", confidence="supported", kind="experience", ids=list(index)),
                     index, "2026-04")
        self.assertEqual(score["event_count"], 1)
