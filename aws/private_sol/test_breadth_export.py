"""Synthetic interview replay only, including partial and mismatched inputs."""
from copy import deepcopy
import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import breadth_export as report
import breadth_run as runner
from test_adaptive_plan import example, fixtures


def sample():
    stage = dict(id="amazon", name="Shop", cards=fixtures())
    result = example()
    plan = result["plan"]
    plan["groups"] = [dict(target=q["target"], scope="personal", choice=0, members=[],
                           why=q["why"], rival=q["rival"]) for q in plan["questions"]]
    result["inventory"] = dict(claims=[
        dict(i=6, r="interest", e=[1], v="concept focus|Porcelain|porcelain"),
        dict(i=7, r="interest", e=[4], v="work focus|@unknown")], links=[], groups=[])
    first = runner.engine.open_stage(stage, [], str(uuid4()), lambda p, s: deepcopy(result),
                                     lambda: True, comparative=runner.POLICY)
    wire = runner.engine.compile_deck(first, "amazon", "r", "t")
    settled = runner.engine.finish(first, ["yes", "yes"])
    receipt = dict(result=deepcopy(result), usage={}, cost=.01, seconds=3., ready_seconds=2.,
                   first_seconds=1., validation_seconds=.1, source="amazon")
    row = report.normalize((stage, receipt, first, settled, wire), dict(detail=4, action_only=0))
    if receipt["result"] != result:
        raise AssertionError("Changed compact receipt")
    return row


def runs():
    source = sample()
    empty = dict(source, name="Fitness", source="health", wire=dict(root=0, nodes=[]),
                 groups=[], effects=[], claims=[], retained=0, ready_seconds=1., seconds=2.)
    joint = dict(source, name="Joint", source="combined", cost=.24, ready_seconds=18., seconds=28.,
                 coverage=dict(rows=1))
    adaptive = dict(partial=True, stages=[source, empty],
                    incomplete=dict(source="combined", cost=.4, seconds=57.))
    consolidated = dict(partial=False, stages=[source, empty, joint])
    return deepcopy(dict(adaptive=adaptive, consolidated=consolidated, breadth=consolidated))


class Checks(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(runner, "DEST", root))
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        self.root = root

    def test_private_reports_and_both_comparisons(self):
        cases = runs()
        before = deepcopy(cases)
        result = report.publish(runner, cases)
        self.assertEqual(before, cases)
        self.assertEqual(result["completed"], 3)
        summary = report.read(self.root/"summary.json")
        self.assertEqual(summary["matched"], ["amazon", "health"])
        self.assertEqual(summary["active"], ["amazon"])
        self.assertEqual(summary["sources"]["breadth"]["median_active"], 2)
        self.assertEqual(summary["sources"]["breadth"]["median_ready"], 1.5)
        self.assertEqual(summary["sources"]["breadth"]["cost"], .02)
        self.assertAlmostEqual(summary["attempts"]["adaptive"]["cost"], .42)
        self.assertAlmostEqual(summary["attempts"]["breadth"]["cost"], .26)
        self.assertIsNone(summary["recovery"]["adaptive"]["joint"])
        self.assertEqual(summary["recovery"]["consolidated"]["joint"]["retained"]["recall"], 1)
        self.assertEqual(summary["recovery"]["adaptive"]["sources"]["retained"]["recall"], 1)
        for key, n in (("adaptive", 2), ("consolidated", 3)):
            output = self.root/key
            compare = report.read(output/"comparison.json")
            self.assertEqual(compare["paired"], n)
            self.assertEqual(compare["baseline"], key)
            self.assertIn("New = breadth", (output/"Comparison.html").read_text())
            with (output/"Comparison.csv").open(encoding="utf-8-sig") as stream:
                self.assertEqual(next(csv.DictReader(stream))["baseline"], key)
        for path in self.root.rglob("*"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600)
        with (self.root/"Claims.csv").open(encoding="utf-8-sig") as stream:
            claims = list(csv.DictReader(stream))
        self.assertEqual(len(claims), 14)
        self.assertEqual(claims[5]["Subject"], "Porcelain")
        self.assertEqual(claims[6]["Status on simulated Yes"], "excluded")
        self.assertIn("unknown evidence field", claims[6]["Notes"])
        self.assertIn("unknown evidence field", (self.root/"Consolidated.html").read_text())
        self.assertNotIn("unknown evidence field", (self.root/"Play.html").read_text())
        for choice in report.compare.CHOICES:
            self.assertIn("**"+choice.title()+" →", (self.root/"Branches.md").read_text())

    def test_unsettled_stage_cannot_enter_summary_or_player(self):
        cases = runs()
        trial = cases["breadth"] = dict(partial=True, stages=cases["breadth"]["stages"][:1])
        manifest = dict(stages=[dict(id="amazon"), dict(id="health", name="Fitness")])
        key = runner.digest(manifest)
        runner.put("hold-1.json", dict(manifest=key, source="health", stamp="s", spent=.01,
                                       maximum=.06, max_output=1000))
        self.assertIsNone(report.metered_tail(runner, manifest, trial))
        runner.put("usage-1.json", dict(status="incomplete", source="health", stamp="s",
                                       usage=dict(input_tokens=200, output_tokens=1000)))
        trial["metered_tail"] = report.metered_tail(runner, manifest, trial)
        result = report.publish(runner, cases)
        self.assertAlmostEqual(result["cost"], .01+runner.engine.price(200, 1000))
        self.assertEqual(result["completed"], 1)
        self.assertFalse((self.root/"report.json").exists())
        self.assertIn("Fitness remained incomplete", (self.root/"partial-Summary.md").read_text())
        self.assertNotIn("Fitness", (self.root/"partial-Play.html").read_text())
        self.assertEqual(report.read(self.root/"partial-summary.json")["matched"], ["amazon"])
        with self.assertRaises(ValueError):
            report.metered_tail(runner, dict(manifest, other=True), trial)

    def test_invalid_reference_order_and_changed_simulation(self):
        cases = runs()
        cases["breadth"]["stages"].reverse()
        with self.assertRaises(ValueError):
            report.publish(runner, cases)
        runner.put("input.json", dict(selection=runner.POLICY.value, simulation=True,
                                      owner="different"))
        runner.put("metrics.json", {})
        with patch.object(runner, "run") as replay, self.assertRaises(ValueError):
            report.replay(runner, dict(simulation=True, owner="original"), {}, True, report.normalize)
        replay.assert_not_called()
