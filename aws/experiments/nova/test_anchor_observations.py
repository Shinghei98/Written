"""Synthetic owner snapshots only. The local projection has no reader."""
from copy import deepcopy
import json
from unittest import TestCase
from uuid import uuid4

from anchor_observations import ACTIONS, project


OWNER = str(uuid4())
OTHER = str(uuid4())
WHEN = "2024-02-02T14:00:00Z"
BEFORE = "2024-01-16T08:00:00Z"


def snapshot(source, rows):
    return dict(at=WHEN, owner_id=OWNER, table="summary_distilled_records",
                connections=[dict(user_id=OWNER, source=source, active=True)],
                records=[dict(user_id=OWNER, source=source, **r) for r in rows])


def pin(**extra):
    return dict(data_type="place", item_id="current", extra=extra)


def day(label, **extra):
    return dict(data_type="activity_day", item_id=label, extra=extra)


def workout(item, instant, minutes, **fields):
    return dict(data_type="workout", item_id=item,
                extra=dict(started_at=instant, duration_min=minutes, **fields))


def hours(offset=0):
    return [dict(data_type="activity_hour", item_id=f"{h:02}:00",
                 extra=dict(hour=h, steps=h*3+offset)) for h in range(24)]


def cards(rows, source="health", **kwargs):
    return project(source, OWNER, snapshot(source, rows), **kwargs)


class FitnessTests(TestCase):
    def test_all_views_in_one_event_and_no_names_sensitive_fields_or_dates(self):
        log = workout("member-secret", BEFORE, 60, energy_kcal=731, distance_km=8.2)
        log.update(name="Running", creator="Hidden tracker", detail="2024-01-15")
        rows = [dict(data_type="age", item_id="age", extra=dict(birth_year=1987)),
                log, day("2024-01-15", steps=3500, active_kcal=891, first_move="08:32"),
                *hours()]
        data = snapshot("health", rows)
        original = deepcopy(data)
        output = project("health", OWNER, data)
        self.assertEqual(data, original)
        self.assertEqual(output, cards(rows[::-1]))
        self.assertEqual(output, cards([*rows, log]))
        self.assertEqual(len(output), 3)
        self.assertEqual({c["action"] for c in output}, ACTIONS["health"])
        self.assertEqual(len({c["event"] for c in output}), 1)
        self.assertEqual(len({c["id"] for c in output}), 3)
        for c in output:
            self.assertEqual(set(c), {"id", "source", "action", "context", "event", "date"})
            self.assertIsNone(c["date"])
            self.assertEqual(c["source"], "health")
            self.assertLessEqual(len(c["context"]), 500)
        private = (OWNER, "member-secret", "2024-", "Running", "Hidden tracker", "kcal",
                   "energy", "distance", "08:32", "1987", "habit", "preference")
        for text in private:
            self.assertNotIn(text, json.dumps(output))
        self.assertEqual(output, cards([dict(log, name="Other", creator="Other"),
                                        day("2024-01-15", steps=3500), *hours()]))

    def test_controlled_types_all_retained_and_equivalent_instants_deduplicated(self):
        rows = [workout("a", "2024-01-01T00:30:00Z", 40, activity_type="rowing"),
                workout("b", "2023-12-31T19:30:00-05:00", 40, activity_type="rowing"),
                workout("c", BEFORE, 50, workout_type="yoga"),
                workout("d", "2024-01-10T12:30:00Z", 30, activity_type="rowing")]
        observed = [c["context"] for c in cards(rows)]
        self.assertEqual(len(observed), 2)
        self.assertIn("Rowing. Distinct logs=2, UTC weeks with logs=2", observed[0])
        self.assertIn("28 days before import=1", observed[0])
        self.assertIn("non-overlapping logs=70 minutes.", observed[0])
        self.assertIn("Yoga. Distinct logs=1", observed[1])
        self.assertEqual(cards(rows), cards(rows[::-1]))

    def test_overlapping_logs_do_not_inflate_totals(self):
        logs = [workout("a", "2024-02-01T08:00:00Z", 90),
                workout("b", "2024-02-01T08:20:00Z", 10),
                workout("c", "2024-02-01T09:00:00Z", 20),
                workout("d", "2024-02-01T09:30:00Z", 33)]
        context = cards(logs)[0]["context"]
        self.assertIn("Distinct logs=4", context)
        self.assertIn("non-overlapping logs=33 minutes.", context)
        self.assertIn("excluded from minutes=3.", context)
        self.assertIn("unavailable", cards(logs[:2])[0]["context"])

    def test_invalid_intervals_and_untyped_text_cannot_nominate_sports(self):
        for row in (workout("a", WHEN, 1), workout("a", BEFORE, 0),
                    workout("a", BEFORE, float("nan")), workout("a", BEFORE, True),
                    workout("a", BEFORE, 30, activity_type="Hidden tracker"),
                    workout("a", BEFORE, 30, activity_type="rowing", workout_type="yoga"),
                    workout("a", BEFORE, 30, start=WHEN),
                    workout("a", "2024-01-30T16:00:00", 5),
                    workout("a", BEFORE, 40, end=BEFORE)):
            self.assertEqual(cards([row]), [])

    def test_boolean_and_numeric_duplicates_cannot_pick_a_winner_by_order(self):
        for good, malformed in (
                (day("2024-01-17", steps=1), day("2024-01-17", steps=True)),
                (workout("id", BEFORE, 1), workout("id", BEFORE, True))):
            self.assertTrue(cards([good]))
            self.assertEqual(cards([good, malformed]), [])
            self.assertEqual(cards([malformed, good]), [])

    def test_local_dates_gaps_zeros_and_missing_values(self):
        rows = [day("2024-02-03", steps=0), day("2024-02-02", steps=500),
                day("2024-02-01", exercise_min=5), day("2024-01-30", steps=1500),
                day("2024-02-04", steps=8500)]
        text = cards(rows)[0]["context"]
        # 14:00 UTC on the 2nd can already be the 3rd locally, never the 4th.
        self.assertIn("3 of 5 spanned, missing within span=2, explicit zeros=1", text)
        self.assertIn("Recorded total=2,000 steps", text)
        self.assertIn("Mon-Fri median=1,000", text)
        self.assertIn("Sat-Sun median=0", text)
        self.assertEqual(cards([rows[2]]), [])
        self.assertEqual(cards([rows[0], day("2024-02-03", steps=500)]), [])

    def test_hour_profile_bound_shares_and_reordered_bins(self):
        rows = hours()
        total = sum(r["extra"]["steps"] for r in rows)
        for r in rows:
            r["extra"]["share"] = f'{r["extra"]["steps"] / total:.4f}'
        good = cards(rows)
        self.assertEqual(good, cards(rows[::-1]))
        self.assertIn("00h=0", good[0]["context"])
        self.assertIn("23h=69", good[0]["context"])
        rows[0]["extra"]["share"], rows[-1]["extra"]["share"] = (
            rows[-1]["extra"]["share"], rows[0]["extra"]["share"])
        self.assertEqual(cards(rows), [])
        for row in rows:
            row["extra"].update(steps=20_000_000, share=.0417)
        self.assertLessEqual(len(cards(rows)[0]["context"]), 500)

    def test_excluded_colliding_and_incomplete_bins(self):
        rows = hours()
        for group in (rows[:-1], rows+[dict(rows[0], excluded=True)],
                      rows+[dict(rows[0], item_id="other")],
                      [dict(rows[0], item_id="01:00"), *rows[1:]],
                      [dict(rows[0], extra=dict(hour=1, steps=1)), *rows[1:]],
                      [dict(rows[0], extra=dict(hour=0, steps=True)), *rows[1:]]):
            self.assertEqual(cards(group), [])
            # A broken histogram cannot wipe a different usable view.
            self.assertEqual(cards(group+[day("2024-01-20", steps=20)])[0]["action"],
                             "Daily step totals")


class PlaceTests(TestCase):
    def test_only_typed_levels_and_separate_explicit_city(self):
        row = pin(city="Red Hills", region="Forest", country="Riverland", district="Park",
                  latitude=12345, longitude=99999)
        row.update(name="Private address", detail="Do not keep")
        result = cards([row, row], "location")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["action"], "Saved area")
        self.assertIn("city, region, country", result[0]["context"])
        for text in ("Red Hills", "Forest", "Riverland", "Park", "latitude", "address",
                     "Do not keep", "home", "residence", OWNER):
            self.assertNotIn(text, json.dumps(result))
        explicit = cards([row], "location", approved_city="Red Hills")
        self.assertIn("Red Hills", explicit[0]["context"])
        with self.assertRaises(ValueError):
            cards([row], "location", approved_city="Forest")
        with self.assertRaises(ValueError):
            cards([row], "location", approved_city=True)

    def test_noncurrent_or_conflicting_place_has_no_observation(self):
        place = pin(city="Red Hills")
        for rows in ([pin(district="District")], [pin(city="123 Main St")],
                     [place, pin(city="Another")], [dict(place, item_id="former")],
                     [place, dict(place, removed_at=WHEN)]):
            self.assertEqual(cards(rows, "location"), [])


class SnapshotTests(TestCase):
    def reject(self, data):
        with self.assertRaisesRegex(ValueError, "Invalid or ineligible"):
            project("health", OWNER, data)

    def test_wrong_owner_source_table_and_time(self):
        data = snapshot("health", hours())
        for change in (dict(owner_id=OTHER), dict(user_id=OTHER), dict(removed=True),
                       dict(table="history"), dict(extra=dict(revoked=True)),
                       dict(at="2999-02-02T00:00:00Z"), dict(captured_at=BEFORE)):
            self.reject(dict(data, **change))
        connection = data["connections"][0]
        for change in (dict(active=False), dict(is_active=False), dict(status="revoked"),
                       dict(connected_at="2024-02-03T00:00:00Z"), dict(withdrawn_at=WHEN),
                       dict(extra=dict(revoked=True)), dict(owner_id=OTHER),
                       dict(user_id=OTHER), dict(source="location"), dict(record_count=23)):
            self.reject(dict(data, connections=[dict(connection, **change)]))
        self.reject(dict(data, connections=[connection, connection]))
        self.reject(dict(data, connections=[dict(user_id=OWNER, source="health")]))
        for change in (dict(user_id=OTHER), dict(owner_id=OTHER), dict(source="location"),
                       dict(payload={}), dict(extra=dict(owner_id=OTHER)),
                       dict(extra=dict(source="location")), dict(distilled_at=WHEN)):
            broken = deepcopy(data)
            broken["records"][0].update(change)
            self.reject(broken)

    def test_generation_and_count_bound_to_authorized_connection(self):
        rows = [dict(r, distilled_at=WHEN) for r in hours()]
        old = dict(workout("a", BEFORE, 20), distilled_at=BEFORE)
        data = snapshot("health", [old, *rows])
        data["connections"][0].update(last_distilled_at=WHEN, record_count=24)
        data["captured_at"] = data.pop("at")
        self.assertEqual(project("health", OWNER, data), cards(hours()))
        self.reject(snapshot("health", [old, *rows]))
        self.reject(snapshot("health", [dict(old, distilled_at="2024-02-03T00:00:00Z")]))
        data["records"].pop()
        self.reject(data)
        data = snapshot("health", [old])
        data["connections"][0]["connected_at"] = WHEN
        self.reject(data)

    def test_tombstone_or_conflicting_copy_cannot_revive_item(self):
        row = workout("one", BEFORE, 22)
        for change in (dict(is_deleted=True), dict(withdrawn_at=WHEN),
                       dict(is_revoked=True), dict(extra=dict(exclude_from_profile=True)),
                       dict(extra=dict(started_at=BEFORE, duration_min=32))):
            altered = dict(row, **change)
            self.assertEqual(cards([row, altered]), [])
            self.assertEqual(cards([altered, row]), [])

    def test_native_extra_fields_and_conflicting_keys(self):
        row = day("2024-01-20", steps=34)
        self.assertEqual(cards([row]), cards([dict(row, extra="steps=34")]))
        for value in ("steps=0;steps=90", "steps=10;STEPS=90", "steps=90;date=2024-01-21",
                      "revoked=true;revoked=false", "user_id="+OTHER+";user_id="+OWNER):
            self.reject(snapshot("health", [dict(row, extra=value)]))
