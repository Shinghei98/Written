"""Synthetic, in-memory original calendar exports."""

from unittest import TestCase
from unittest.mock import MagicMock

from written_ontology.sol_ical import read_calendar


def calendar(*events, metadata=""):
    folder = MagicMock()
    path = folder.__truediv__.return_value
    folder.is_symlink.return_value = path.is_symlink.return_value = False
    path.read_text.return_value = (
        f"BEGIN:VCALENDAR\nVERSION:2.0\n{metadata}\n"
        + "".join(f"BEGIN:VEVENT\n{event}\nEND:VEVENT\n" for event in events)
        + "END:VCALENDAR\n"
    )
    return folder


EVENT = "SUMMARY:Clay studio\nDTSTART:20260210T103000Z"


class PersonalCalendar(TestCase):
    def test_receipt_default_does_not_widen(self):
        folder = calendar(
            "SUMMARY:Flight to SEA (AA 101)\nDTSTART:20260210T103000Z\nDESCRIPTION:Not a receipt",
            EVENT + "\nATTENDEE:mailto:guest@example.org",
            EVENT + "\nRRULE:FREQ=WEEKLY",
            "SUMMARY:Workshop\nDTSTART;VALUE=DATE:20260211",
            "SUMMARY:Study group\nDTSTART:20260211T193000",
        )
        self.assertEqual(read_calendar(folder), [{
            "source": "personal_calendar", "data_type": "event", "name": "Flight to SEA (AA 101)",
            "extra": {"start": "2026-02-10T10:30:00+00:00"},
        }])
        self.assertEqual(len(read_calendar(folder, full_context=True)), 5)
        folder.__truediv__.assert_called_with("calendar.ics")

    def test_explicit_appointment_context_and_recurrence(self):
        folder = calendar(
            'DTSTART;TZID="Asia/Taipei":20260210T103000\nDTEND;TZID=Asia/Taipei:20260210T113000\n'
            "SUMMARY:陶藝\\, 手拉\n 坯\nDESCRIPTION:Prepare clay\\nTry glazing\\; take notes\n"
            "LOCATION:Studio\\, Room B\nCATEGORIES:Practice,Arts\\, craft\nCATEGORIES:Practice\n"
            "RRULE:FREQ=WEEKLY;BYDAY=TU,TH;COUNT=50\nSTATUS:TENTATIVE\n"
            "BEGIN:VALARM\nDESCRIPTION:Alarm text\nEND:VALARM"
        )
        self.assertEqual(read_calendar(folder, full_context=True), [{
            "source": "personal_calendar", "data_type": "event", "name": "陶藝, 手拉坯",
            "detail": "Prepare clay Try glazing; take notes",
            "extra": {"start": "2026-02-10T02:30:00+00:00", "end": "2026-02-10T03:30:00+00:00",
                      "all_day": False, "recurring": True, "status": "tentative",
                      "rrule": "FREQ=WEEKLY;BYDAY=TU,TH;COUNT=50",
                      "location": "Studio, Room B", "categories": ["Practice", "Arts, craft"]},
        }])

    def test_dates_and_floating_times_retain_precision(self):
        folder = calendar(
            "TITLE:Fair\nDTSTART;VALUE=DATE:20260210\nDTEND;VALUE=DATE:20260212",
            "SUMMARY:Make-up class\nDTSTART:20260213T103000\nRECURRENCE-ID:20260210T103000",
            "SUMMARY:Invalid date\nDTSTART:20260230",
            "SUMMARY:Unknown zone\nDTSTART;TZID=Unknown/Zone:20260210T103000",
            "SUMMARY:Ambiguous\nDTSTART;TZID=America/New_York:20261101T013000",
            "SUMMARY:Missing hour\nDTSTART;TZID=America/New_York:20260308T023000",
        )
        fair, makeup = read_calendar(folder, full_context=True)
        self.assertEqual(fair["name"], "Fair")
        self.assertEqual(fair["extra"], {"start": "2026-02-10", "end": "2026-02-12",
                                         "all_day": True, "recurring": False})
        self.assertEqual(makeup["extra"], {"start": "2026-02-13T10:30:00", "recurring": True,
                                           "all_day": False, "recurrence_id": "2026-02-10T10:30:00"})

    def test_excluded_and_sensitive_events_stay_out(self):
        for prop in (
            "STATUS:cancelled", "STATUS:DELETED", "STATUS:DECLINED",
            'ATTENDEE;CN="Guest: Other";PARTSTAT="DECLINED":mailto:g@example.org',
            "CLASS:PRIVATE", "CLASS:CONFIDENTIAL", "X-SENSITIVITY:personal",
            "X-CALENDARSERVER-ACCESS:PRIVATE", "X-OWNER-PARTSTAT:declined",
            "X-WRITTEN-IS-SYNTHETIC:1", "X-DELETED:TRUE", "X-EXCLUDED:yes",
            "X-LIFECYCLE-STATE:revoked", "X-REMOVED-AT:20260203", "X-SHARED-THIRD-PARTY:1",
            "SUMMARY:Another title", "DTSTART:20260211T103000Z", "DTEND:20260209T123000Z",
            "DTEND:20260211", "DTEND;TZID=Asia/Taipei:20260211T103000Z",
        ):
            with self.subTest(prop=prop):
                self.assertEqual(read_calendar(calendar(f"{EVENT}\n{prop}"), full_context=True), [])
        for metadata in ("METHOD:CANCEL", "X-SYNTHETIC:TRUE"):
            self.assertEqual(read_calendar(calendar(EVENT, metadata=metadata), full_context=True), [])
        self.assertEqual(read_calendar(calendar(EVENT.replace("Clay studio", "Doctor visit")),
                                       full_context=True), [])

    def test_private_details_contacts_and_urls_not_forwarded(self):
        folder = calendar(
            EVENT + '\nATTENDEE;CN="Third Party";PARTSTAT=ACCEPTED:mailto:guest@example.org\n'
            "ORGANIZER:mailto:host@example.org\nCONTACT:Private Name\nUID:raw-id\n"
            "URL:https://example.org/secret\nATTACH:file:///not-read\nDESCRIPTION:Ask Third Party\n"
            "LOCATION:Private Name\nCATEGORIES:Art,token=myKey\nRRULE:FREQ=DAILY;X-KEY=123",
        )
        self.assertEqual(read_calendar(folder, full_context=True), [{
            "source": "personal_calendar", "data_type": "event", "name": "Clay studio", "detail": "",
            "extra": {"start": "2026-02-10T10:30:00+00:00", "all_day": False,
                      "recurring": True, "categories": ["Art"]},
        }])
        for value in ("https://example.org", "mailto:guest@example.org", "Call +1 (212) 555 0123",
                      "Password: letMeIn", "Meeting ID: 1234", "Door code 1234", "PIN 1234",
                      "API key: secret", "Code: 8888", "access_key=abcd", "Confirmation #ABDE",
                      "<a href='example.org'>click</a>"):
            with self.subTest(value=value):
                row, = read_calendar(calendar(f"{EVENT}\nDESCRIPTION:{value}"), full_context=True)
                self.assertEqual(row["detail"], "")

    def test_explicit_offsets_and_rdate_only(self):
        folder = calendar("SUMMARY:Open workshop\nDTSTART:20260210T100000+0830\n"
                          "DTEND:20260210T123000+08:30\nRDATE:20260217T100000+0830")
        row, = read_calendar(folder, full_context=True)
        self.assertEqual(row["extra"], {"start": "2026-02-10T01:30:00+00:00",
                                        "end": "2026-02-10T04:00:00+00:00",
                                        "all_day": False, "recurring": True})

    def test_absence_and_invalid_files(self):
        folder = calendar(EVENT)
        path = folder.__truediv__.return_value
        path.exists.return_value = False
        self.assertIsNone(read_calendar(folder, full_context=True))
        path.exists.return_value = path.is_symlink.return_value = True
        with self.assertRaises(ValueError):
            read_calendar(folder, full_context=True)
        path.read_text.assert_not_called()
        path.is_symlink.return_value = False
        path.read_text.return_value = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:hidden\nEND:VCALENDAR"
        with self.assertRaisesRegex(ValueError, "^Invalid calendar structure$"):
            read_calendar(folder, full_context=True)
