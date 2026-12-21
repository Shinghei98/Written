"""Synthetic owner permission, receipt and source isolation tests."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from written_ontology.sol_evidence import prepare
from written_ontology.sol_ical import read_calendar
from written_ontology.sol_pipeline import rank

KEY = b"synthetic-owner-only"


def event(source="apple_calendar", **extra):
    return dict(source=source, data_type="event", item_id="private-id", name="FLIGHT to SEA (AA 101)",
                detail="hidden", extra=dict({"cal_type": "local", "start": "2026-02-10T10:00:00Z",
                "end": "2026-02-10T14:00:00Z", "reservation_id": "no-export"}, **extra))


def project(records, grants=None):
    sources = sorted({r["source"] for r in records})
    snap = dict(at="2026-08-12", connections=sources, records=records)
    return prepare(snap, grants if grants is not None else {s: "owner_private_sol" for s in sources}, KEY)


class OwnerInputs(unittest.TestCase):
    def test_calendar_mirrors_and_closed_sources(self):
        rows = [event(), event("outlook_calendar"), event("google_calendar"), event("health"),
                event("youtube"), event("twitter"), event("personal_calendar"), event("personal_x")]
        cards, _, _ = project(rows)
        self.assertEqual({c["source"] for c in cards}, {"apple_calendar", "outlook_calendar"})
        self.assertEqual(len({c["event"] for c in cards}), 1)
        self.assertTrue(all(c["context"] == "Seattle" and c["date"] == "2026-02" for c in cards))
        for secret in ("AA 101", "private-id", "no-export", "hidden"):
            self.assertNotIn(secret, str(cards))
        index = {c["id"]: c for c in cards}
        claim = dict(label="Scheduled flight", kind="experience", confidence="supported", ids=list(index))
        ranked = rank(claim, index, "2026-08")
        self.assertEqual(ranked["event_count"], 1)
        self.assertEqual(ranked["score"], rank(dict(claim, ids=[cards[0]["id"]]), index, "2026-08")["score"])
        self.assertEqual(project(rows, {})[0], [])

    def test_mirrors_removals_and_sensitive_events_stay_out(self):
        rows = [event(account="gmail"), event("outlook_calendar", provider="google"), event(synthetic="1"),
                event(removed_by_user="1"), event(revoked_at="2026-03-10"), event(sensitivity="confidential"),
                event(excluded="true"), event(status="cancelled"), event(attendee_declined="true"),
                event(cal_type="caldav"), event(start="2030-01-01T10:00:00Z", end="2030-01-01T20:00:00Z")]
        self.assertEqual(project(rows)[0], [])

    def test_only_machine_tallies_and_only_when_granted(self):
        item = dict(source="photos", data_type="photo_label", name="fountain pen",
                    item_id="fountain_pen", extra={"photos":"37", "first":"2026-02", "last":"2026-07"})
        rows = [item, dict(item, data_type="album"), dict(item, name="sensitive text"),
                dict(item, name="other", item_id="other", removed_by_user=True)]
        self.assertEqual(project(rows)[0], [])
        cards, _, _ = project(rows, {"photos":"owner_device_labels_sol"})
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["context"], "fountain pen · 37 images")
        self.assertIsNone(cards[0]["event"])

    def test_direct_calendar_export_and_isolation(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            content = ("BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nSUMMARY:FLIGHT to SEA (AA 101)\n"
                       "DTSTART:20260210T100000Z\nDTEND:20260210T140000Z\n"
                       "DESCRIPTION:private context\nEND:VEVENT\nEND:VCALENDAR\n")
            (path / "calendar.ics").write_text(content)
            empty = dict(at="2026-08-10", records=[], connections=[])
            cards, groups, scope = prepare(empty, {}, KEY, personal_calendar=read_calendar(path))
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0]["source"], "personal_calendar")
            packet = cards[0]["context"]
            self.assertIn("Seattle", packet)
            self.assertNotIn("private context", packet)
            self.assertNotIn("AA 101", packet)
            for line in ["CLASS:PRIVATE", "ATTENDEE:someone", "STATUS:CANCELLED", "RRULE:FREQ=WEEKLY"]:
                (path / "calendar.ics").write_text(content.replace("DESCRIPTION:private context", line))
                self.assertEqual(read_calendar(path), [])
