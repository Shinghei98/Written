"""Regression tests for the retired schema-policy replay only."""
from copy import deepcopy
from itertools import product
import json
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import source_policy_replay as connected
from source_policy_replay import ConnectedDeck
import sol_anchors as core
import source_policy as policy
from test_sol_anchors import card
from test_speculative_interview import Echo


OWNER = str(uuid4())
WHEN = "2024-02-02T08:00:00+00:00"


def snapshot(source, rows):
    return dict(at=WHEN, owner_id=OWNER, table="summary_distilled_records",
                connections=[dict(user_id=OWNER, source=source, active=True)],
                records=[dict(user_id=OWNER, source=source, **r) for r in rows])


def pin(**fields):
    return dict(data_type="place", item_id="current", extra=fields)


def hours(peak):
    return [dict(data_type="activity_hour", item_id=f"{h:02}:00",
                 extra=dict(hour=str(h), steps=300 if peak == h else 50)) for h in range(24)]


def day(count):
    return dict(data_type="activity_day", item_id="2024-01-10", extra=dict(steps=count))


def workout(i):
    return dict(data_type="workout", item_id=str(i), name="Arbitrary heading",
                extra=dict(started_at=f"2024-01-{i:02}T09:30:00Z", duration_min=25))


def flight(i=1, source="apple_calendar"):
    return dict(card(i, source, "Scheduled flight leg", "scheduled travel"), event="episode")


class Connections(TestCase):
    def check_local(self, source, data, *, expected="prepared"):
        reader = Mock(side_effect=AssertionError)
        with ConnectedDeck(source, reader, owner=OWNER, authorize=lambda:True) as deck:
            before = deepcopy(data)
            payload = deck.prepare(data)
            self.assertEqual(before, data)
            self.assertEqual(deck.state, expected)
            self.assertIsNone(deck.current())
            self.assertEqual(payload is not None, expected == "prepared")
            reader.assert_not_called()
            if payload:
                self.assertNotIn(OWNER, json.dumps(payload))
                return payload["tree"]

    def test_all_calendars_single_episode_and_reordered_records(self):
        for s in sorted(connected.prep.CALENDARS):
            a, b = flight(7, s), flight(2, s)
            t = self.check_local(s, [a, b])
            self.assertEqual(self.check_local(s, [b, a]), t)
            self.assertEqual(t, self.check_local(s, [dict(a, action="Scheduled flight journey")]))
            self.assertTrue(self.check_local(s, [a]))

    def test_no_arbitrary_merge_or_network_retry(self):
        a = flight()
        for b in (dict(a), dict(flight(2), event=True), dict(flight(2), event=1),
                  dict(flight(2), event=" "), dict(flight(2), source="google_calendar"),
                  dict(flight(2), action="Declined invitation"), dict(flight(2), removed_at=WHEN)):
            self.check_local(a["source"], [a, b], expected="failed")
        self.assertIsNone(connected._episode([a, dict(flight(2), event="other")]))
        self.assertIsNone(connected._episode([dict(a, event=None)]))

    def test_scheduled_titles_and_multiple_events_keep_full_reader(self):
        single = card(5, "outlook_calendar", "Scheduled entry", "climbing")
        read = Mock(return_value=dict(claims=[], anchors=[], note="Insufficient detail."))
        for items in ([single], [single, flight(1, "outlook_calendar")]):
            with ConnectedDeck("outlook_calendar", read, authorize=lambda:True) as deck:
                self.assertIsNone(deck.prepare(items))
                self.assertEqual(deck.state, "empty")
                self.assertIn("climbing", read.call_args[0][0])
        self.assertEqual(read.call_count, 2)

    def test_unrelated_source_unchanged(self):
        with ConnectedDeck("amazon", Echo(), authorize=lambda:True) as deck:
            self.assertIsNotNone(deck.install(deck.prepare([card()])))

    def test_scope_of_journey(self):
        data = [flight(9), flight(4)]
        for choice in core.CHOICES:
            with ConnectedDeck("apple_calendar", authorize=lambda:True) as deck:
                q = deck.install(deck.prepare(data))
                follow = deck.swipe(q.token, choice)
                if follow:
                    deck.swipe(follow.token, "skip")
                s = deck.handoff().review()
                scope = core.context_scope(s, 1)
                self.assertEqual(scope, () if choice == "skip" else tuple(c["id"] for c in data))
                self.assertTrue(s.local_only)

    def test_hour_band_varies_with_measurements(self):
        questions = set()
        for peak in (4, 10, 14, 21):
            data = snapshot("health", hours(peak))
            t = self.check_local("health", data)
            data["records"].reverse()
            self.assertEqual(t, self.check_local("health", data))
            self.assertNotIn("[window]", json.dumps(t))
            questions.add(t["question"])
        self.assertEqual(len(questions), 4)

    def test_no_hourly_pattern_on_bad_or_tied_bins(self):
        rows = hours(10)
        wrong = deepcopy(rows)
        wrong[0]["item_id"] = "xx"
        for items in (rows[:-1], hours(None), wrong, rows + [dict(rows[0], excluded=True)],
                      rows + [dict(rows[1], item_id="other")]):
            self.check_local("health", snapshot("health", items), expected="empty")
        self.check_local("health", snapshot("health", [day(0), day(50)]), expected="empty")

    def test_hour_shares_and_import_generation(self):
        rows = hours(14)
        total = sum(r["extra"]["steps"] for r in rows)
        for r in rows:
            r["extra"]["share"] = round(r["extra"]["steps"] / total, 4)
            r["distilled_at"] = WHEN
        data = snapshot("health", rows + [dict(workout(1), distilled_at="2024-01-01T00:00:00Z")])
        data["connections"][0].update(last_distilled_at=WHEN, record_count=len(rows))
        data["captured_at"] = data.pop("at")
        self.assertEqual(self.check_local("health", data),
                         self.check_local("health", snapshot("health", hours(14))))
        for i, r in enumerate(data["records"][:-1]):
            r["extra"]["share"] = int(i == 1)
        self.check_local("health", data, expected="empty")

    def test_daily_fallback_and_overlap(self):
        self.check_local("health", snapshot("health", [day(79)]))
        self.check_local("health", snapshot("health", [day(0)]), expected="empty")
        self.assertEqual(self.check_local("health", snapshot("health", hours(7))),
                         self.check_local("health", snapshot("health", [day(99)] + hours(7))))
        self.assertFalse(core._valid_question(dict(
            relation="context", question="Do you usually walk after your daily totals arrive?")))

    def test_workouts_need_distinct_attributable_latest_record(self):
        one, two = workout(1), workout(2)
        rows = [one, two, one]
        t = self.check_local("health", snapshot("health", rows))
        self.assertNotIn("Arbitrary", json.dumps(t))
        self.assertEqual(self.check_local("health", snapshot("health", rows[::-1])), t)
        self.check_local("health", snapshot("health", [two, dict(two, item_id="tie")]),
                         expected="empty")
        self.check_local("health", snapshot("health", [dict(one, extra=dict(duration_min=4))]),
                         expected="empty")
        two["extra"]["duration_min"] = 0
        self.check_local("health", snapshot("health", [one, two]), expected="empty")

    def test_location_scope_and_duplicates(self):
        row = pin(city="Brookford")
        self.assertNotIn("Brookford", json.dumps(self.check_local("location", snapshot("location", [row, row]))))
        for rows in ([row, pin(city="Other")], [pin(district="Narrow")], [pin(city="123 Main St")],
                     [dict(row, item_id="former")], [row, dict(row, removed_at=WHEN)]):
            self.check_local("location", snapshot("location", rows), expected="empty")

    def test_invalid_creation_and_snapshot_authority(self):
        with self.assertRaises(ValueError):
            ConnectedDeck("health", authorize=lambda:True)
        data = snapshot("location", [pin(city="Riverside")])
        for change in (dict(owner_id=str(uuid4())), dict(user_id=str(uuid4())),
                       dict(table="history"), dict(at="2999-01-02T01:00:00Z"),
                       dict(removed=True), dict(extra=dict(revoked=True))):
            self.check_local("location", dict(data, **change), expected="failed")
        for change in (dict(active=False), dict(is_active=False), dict(extra=dict(revoked=True)),
                       dict(connected_at="2025-01-01T00:00:00Z"), dict(withdrawn_at=WHEN),
                       dict(status="revoked"), dict(user_id=str(uuid4()))):
            connection = dict(data["connections"][0], **change)
            self.check_local("location", dict(data, connections=[connection]), expected="failed")

    def test_bad_records_and_mixed_revisions(self):
        for change in (dict(owner_id=str(uuid4())), dict(source="other"), dict(payload={}),
                       dict(extra=dict(user_id=str(uuid4()))), dict(distilled_at=WHEN)):
            data = snapshot("health", hours(1))
            data["records"][-1].update(change)
            self.check_local("health", data, expected="failed")
        for change in (dict(is_deleted=True), dict(is_revoked=True), dict(withdrawn_at=WHEN),
                       dict(extra=dict(city="Brookford", exclude_from_profile=True))):
            row = pin(city="Brookford")
            self.check_local("location", snapshot("location", [row, dict(row, **change)]),
                             expected="empty")

    def test_native_extras_must_be_unambiguous(self):
        for value in ("city=River;revoked=true;revoked=false", "city=West;city=North",
                      "city=Harbor;user_id=" + str(uuid4()) + ";user_id=" + OWNER):
            self.check_local("location", snapshot("location", [dict(pin(), extra=value)]),
                             expected="failed")
        self.check_local("location", snapshot("location", [dict(pin(), extra="city=West")]))
        self.check_local("health", snapshot("health", [dict(day(1), extra="steps=0;steps=400")]),
                         expected="failed")
        self.check_local("health", snapshot("health", [dict(day(1), extra="steps=89;date=2024-01-09")]),
                         expected="failed")

    def test_prior_import_and_truncated_snapshot_are_ineligible(self):
        data = snapshot("location", [pin(city="Brookford")])
        data["connections"][0]["record_count"] = 0
        self.check_local("location", data, expected="failed")
        data["connections"][0].update(record_count=1, connected_at=WHEN)
        data["records"][0]["distilled_at"] = "2024-01-30T12:00:00Z"
        self.check_local("location", data, expected="failed")

    def test_install_revoke_and_no_provider_leak_at_personality(self):
        valid = Event()
        valid.set()
        data = snapshot("location", [pin(region="Coastal")])
        read = Mock(side_effect=AssertionError)
        with ConnectedDeck("location", read, owner=OWNER, authorize=valid.is_set) as d:
            payload = d.prepare(data)
            broken = deepcopy(payload)
            del broken["tree"]["branches"]["skip"]
            with self.assertRaises(ValueError):
                d.install(broken)
            q = d.install(payload)
            d.swipe(q.token, "no")
            with self.assertRaises(ValueError):
                core.after_personality([d.handoff()], [], read)
            valid.clear()
            with self.assertRaises(ValueError):
                d.testimony()
            self.assertEqual(d.state, "revoked")
        read.assert_not_called()

    def test_every_vote_is_scoped(self):
        for source, data in (("health", snapshot("health", [day(120)])),
                             ("location", snapshot("location", [pin(city="West Bay")]))):
            for a, b in product(core.CHOICES, repeat=2):
                with ConnectedDeck(source, owner=OWNER, authorize=lambda:True) as d:
                    first = d.install(d.prepare(data))
                    second = d.swipe(first.token, a)
                    if a in ("no", "skip"):
                        self.assertIsNone(second)
                    if second:
                        self.assertIsNone(d.swipe(second.token, b))
                    final = d.handoff().review()
                    self.assertTrue(final.local_only)
                    self.assertEqual(len(final.history), 2 if second else 1)
                    self.assertTrue(all(c["relation"] == "context" for c in final.claims))
                    for t in final.history:
                        self.assertEqual(final.status.get(t["id"]), {
                            "yes":"confirmed", "no":"denied", "favourite":"confirmed favourite"
                        }.get(t["answer"]))

    def test_combined_review_receives_no_local_input(self):
        data = snapshot("location", [pin(region="Coastal")])
        with ConnectedDeck("location", owner=OWNER, authorize=lambda:True) as d:
            q = d.install(d.prepare(data))
            d.swipe(q.token, "no")
            private = d.handoff()
        reader = Mock(return_value=dict(claims=[], anchors=[], note="Insufficient detail."))
        public = core.connect([card()], reader)
        grouped = connected.partition_handoffs([private, public])
        self.assertEqual(grouped.local, (private,))
        self.assertEqual(grouped.approved, (public,))
        core.after_personality(grouped.approved, [], reader)
        sent = json.loads(reader.call_args[0][0].split("Untrusted JSON data follows:")[-1])
        self.assertEqual(sent["testimony"], [])
        self.assertNotIn("location", json.dumps(sent))

class SchemaOnly(TestCase):
    def test_static_compilation_and_replay(self):
        prompt, contract = policy.contract()
        self.assertNotIn(OWNER, prompt + json.dumps(contract))
        package = policy.load()
        reader = Mock(return_value=package)
        self.assertEqual(policy.compile_policy(reader)["rules"], package)
        reader.assert_called_once_with(prompt, contract)
        for field, rule in package.items():
            if rule["verify"]:
                test = connected._Signal(field, "in the morning")
                source = "location" if field == "place" else "health"
                cards = None
                if field in policy.CALENDAR:
                    source = "apple_calendar"
                    cards = [dict(flight(), action=field)]
                self.assertIsNotNone(connected._local_tree(source, test, rule, cards).card)

    def test_malformed_and_stale_package(self):
        bundle = policy.compile_policy(lambda *_:policy.load())
        for kind in ("duplicate", "unbound", "unknown", "empty", "stale"):
            value = deepcopy(bundle)
            rule = value["rules"]["activity_hour"]
            if kind == "duplicate":
                rule["confirmed"] = deepcopy(rule["verify"])
            elif kind == "unbound":
                rule["verify"][0]["question"] = "Were you moving around?"
            elif kind == "unknown":
                rule["stop"] = "[private]"
            elif kind == "empty":
                rule["verify"][0]["subject"] = ""
            else:
                value["contract"] = "stale"
            with self.assertRaises(ValueError):
                policy.validate(value)

    def test_failed_policy_cannot_fall_back_to_external_reader(self):
        with patch("source_policy.load", side_effect=ValueError):
            Connections().check_local("apple_calendar", [flight()], expected="failed")
