"""Invented owner snapshots only. No HealthKit, storage or network access."""

import unittest

from written_ontology.sol_evidence import prepare
from written_ontology.sol_fitness import render_fitness


GRANT = {"health": "owner_fitness_local"}
START = "2030-02-06T07:00:00+08:00"


def row(kind="workout", key="private-identifier", **extra):
    return dict(source="health", data_type=kind, item_id=key, name="Raw sport",
                creator="Sensitive device", detail="<script>leak()</script>", extra=extra)


def snapshot(*records):
    return dict(at="2030-02-09T00:00:00Z", connections=["health"], records=list(records))


def render(*records):
    return render_fitness(snapshot(*records), GRANT)


class OwnerFitnessTests(unittest.TestCase):
    def test_current_grant_active_connection_and_timestamp_are_all_required(self):
        snap = snapshot(row(duration_min=20, started_at=START))
        for grant in (None, {}, dict(GRANT, revoked=True), {"health": True}, {"health": "owner_private_sol"},
                      {"healthkit": "owner_fitness_local"}):
            with self.subTest(grant=grant), self.assertRaises(ValueError):
                render_fitness(snap, grant)
        for bad in (dict(connections=[]), dict(connections="health"),
                    dict(connections=["health", {"source": "health", "revoked": True}]),
                    dict(at="2030-02-06T10:00:00"), dict(at=None), dict(records="health"),
                    dict(synthetic=True), dict(revoked_at=START), dict(lifecycle_state="removed")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                render_fitness(dict(snap, **bad), GRANT)
        for grant in (GRANT, {"health": "owner_private_sol"}):
            cards, groups, _ = prepare(snap, grant, b"x" * 32)
            self.assertEqual((cards, groups), ([], []))

    def test_only_completed_workout_records_and_controlled_labels(self):
        device = row(started_at=START, duration_min="45", heart_rate="private-123",
                     route="https://example.test", distance_km="999.9")
        typed = row(key="private-b", activity_type="biking", start=START,
                    end="2030-02-06T07:12:30+08:00")
        html = render(device, typed, device)
        self.assertEqual(html, render(typed, device))
        self.assertIn("2 workout records · 1 recorded date", html)
        self.assertIn("1 workout record · 1 recorded date", render(device))
        self.assertIn(START, html)
        self.assertIn("Recorded workout</td><td>45", html)
        self.assertIn("Cycling</td><td>12.5", html)
        self.assertIn("default-src 'none'", html)
        for text in ("Raw sport", "Sensitive device", "leak", "private-", "999.9",
                     "https://", "<script", "<img", " src=", " href="):
            self.assertNotIn(text, html)

    def test_missing_measurements_are_distinct_from_zero_and_bins_are_separate(self):
        first = row("activity_day", "2030-01-30", steps=0, exercise_min=22, first_move="04:00")
        mirror = row("activity_day", "other", date="2030-01-30", steps=0, exercise_min=22)
        second = row("activity_day", "2030-02-01", active_kcal=220, steps=8100)
        hour = row("activity_hour", "07:00", hour="7", steps="25000", share="0.125")
        html = render(first, hour, mirror, second)
        self.assertIn("2 recorded days · 2030-01-30 to 2030-02-01", html)
        self.assertIn("22</td><td>0</td><td>—", html)
        self.assertIn("—</td><td>8,100</td><td>220", html)
        self.assertIn("1 of 24 hourly bins", html)
        self.assertIn("07:00</td><td>25,000</td><td>12.50%", html)
        self.assertNotIn("04:00", html)
        self.assertIn("Workouts</h2><p>Coverage is unknown.", html)

    def test_ineligible_versions_cannot_resurrect_a_record(self):
        good = row(duration_min=20, started_at=START)
        for flag in (dict(synthetic=True), dict(is_synthetic="1"), dict(excluded=True),
                     dict(removed_by_user=""), dict(markedRemoved=True), dict(revoked_at=START),
                     dict(lifecycle_state="inactive"), dict(active=False), dict(removed_at=START), dict(revoked=True),
                     dict(origin="synthetic"), dict(excluded="unclear")):
            for bad in (dict(good, **flag), dict(good, extra={**good["extra"], **flag})):
                with self.subTest(flag=flag):
                    self.assertEqual(render(good, bad), render())
        self.assertEqual(render(good, row(duration_min=30, started_at=START)), render())

    def test_unsupported_invalid_or_future_records_are_unknown(self):
        bad = [
            None, {}, row("age", value=25), row("biological_sex", raw="1"),
            row("sleep", stage="asleep", start=START, end="2030-02-06T14:00:00+08:00"),
            dict(row(duration_min=20, started_at=START), source="other"),
            dict(row(), extra="duration_min=20"), row(key="", started_at=START, duration_min=30),
            row(activity_type="private", duration_min=20, start=START),
            row(started_at=START, duration_min="nan"), row(started_at=START, duration_min=True),
            row(started_at="2030-02-08T23:50:00Z", duration_min=20),
            row(started_at="2030-02-08T23:50:00", duration_min=5),
            row(started_at=START, duration_min=10, end="bad"),
            row("activity_day", "2030-02-01", steps="0;exercise_min=60"),
            row("activity_day", "2030-02-01", exercise_min=1441),
            row("activity_day", "2030-02-10", steps=70),
            row("activity_hour", hour=12, share=2), row("activity_hour", hour=24, steps=4),
        ]
        self.assertEqual(render().count("Coverage is unknown."), 3)
        for record in bad:
            with self.subTest(record=record):
                self.assertEqual(render(record), render())

    def test_conflicting_days_and_hour_bins_are_quarantined(self):
        self.assertEqual(render(row("activity_day", "2030-01-02", steps=20),
                                row("activity_day", "copy", date="2030-01-02", steps=10)), render())
        self.assertEqual(render(row("activity_hour", "a", hour=7, steps=10),
                                row("activity_hour", "b", hour=7, steps=11)), render())
        incoherent = [row("activity_hour", str(h), hour=h, share=0.5) for h in range(24)]
        self.assertEqual(render(*incoherent), render())
