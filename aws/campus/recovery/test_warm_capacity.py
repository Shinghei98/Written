"""Offline regressions for the 7e ready-worker scenarios."""
from unittest import TestCase

from aws.campus.recovery.warm_capacity import project


class WarmCapacity(TestCase):
    def test_first_cohort_versus_burst(self):
        staggered = project([537] * 25, 72, 8)
        self.assertEqual(staggered["wait_p95_s"], 0)
        self.assertEqual(staggered["finish_p95_s"], 537)
        self.assertTrue(staggered["fits_modeled_targets"])
        burst = project([537] * 25, 0, 16)
        self.assertEqual(burst["wait_p95_s"], 537)
        self.assertEqual(burst["finish_p95_s"], 1074)
        self.assertFalse(burst["fits_modeled_targets"])

    def test_fifty_spaced_imports(self):
        small = project([150] * 50, 36, 4)
        self.assertEqual((small["wait_p95_s"], small["finish_p95_s"]), (66, 216))
        self.assertEqual(project([537] * 50, 36, 8)["wait_p95_s"], 1245)
        self.assertEqual(project([537] * 50, 36, 16)["wait_p95_s"], 0)

    def test_global_pacing_still_limits_ready_workers(self):
        paced = project([45] * 50, 36, 16, starts_per_minute=1)
        # The 48th job waits 47 * (60 - 36)s. The scheduled baseline in
        # cohort.py adds another 60s for the first missed scheduler tick.
        self.assertEqual(paced["wait_p95_s"], 1128)
        self.assertFalse(paced["fits_modeled_targets"])
        self.assertEqual(project([45] * 50, 36, 16, starts_per_minute=2)["wait_p95_s"], 0)
        self.assertEqual(project([1] * 4, 0, 4, starts_per_minute=7)["wait_p95_s"], 26)

    def test_variable_durations_reuse_earliest_free_slot(self):
        # Slot one stays busy while slot two handles the other three jobs.
        result = project([80, 15, 10, 1], 0, 2)
        self.assertEqual(result["wait_p95_s"], 25)
        self.assertEqual(result["finish_p95_s"], 80)

    def test_expiry_outside_p95_still_fails(self):
        result = project([1] * 19 + [7200], 0, 20)
        self.assertEqual(result["finish_p95_s"], 1)
        self.assertEqual(result["past_expiry"], 1)
        self.assertFalse(result["fits_modeled_targets"])

    def test_invalid_assumptions(self):
        for inputs in (([], 0, 4), ([0], 0, 4), ([1], -1, 4), ([1], 0, 0), ([1], 0, 4, 0)):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                project(*inputs)
