"""Synthetic reports only. No model, credentials, or private input directory."""
from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adaptive_compare as review


ROW = "Row 14 · Shop · order · synthetic secret"
OTHER = "Row 18 · Shop · order · synthetic accessory"


def claim(key, topic="Ceramics", relation="enjoys", status="unresolved", support=(), against=()):
    return dict(id=key, subject=topic, relation=relation, status=status,
                support=list(support), against=list(against))


def node(key, question, yes=0, no=0, skip=0, favourite=0):
    return dict(id=key, question=question, next=dict(yes=yes, no=no, skip=skip, favourite=favourite))


def stage(*claims, source="shop", **updates):
    row = dict(source=source, name="Shop", claims=claims, seconds=3.5, cost=.028984,
               retained=sum(c["status"] not in ("excluded", "conditional") for c in claims),
               wire=dict(root=0, nodes=[]), effects=[])
    return dict(row, **updates)


def report(*rows, recheck=False):
    return dict(stages=list(rows), recheck=recheck)


def incomplete(**updates):
    status = dict(source="gallery", status="incomplete", cost=.42, seconds=8.25,
                  input_tokens=2274, output_tokens=330)
    return dict(status, **updates)


class Comparison(TestCase):
    def setUp(self):
        offline = patch("socket.socket.connect", side_effect=AssertionError)
        offline.start()
        self.addCleanup(offline.stop)

    def test_duplicate_keys_reserve_exact_claims_before_suggestions(self):
        old = stage(claim(1, support=[ROW]), claim(2, support=[OTHER]), claim(3, "Ceramicss"))
        new = stage(claim(8, "  ＣERAmiCs ", " ENJOYS ", support=[OTHER]),
                    claim(9, "Pottery", support=[ROW]))
        data = review.compare(report(old), report(new))
        pairs = data["stages"][0]["details"]["retained"]["pairs"]
        self.assertEqual([(p["previous"], p["new"], p["basis"]) for p in pairs],
                         [(2, 8, "exact"), (1, 9, "citation")])
        t = data["totals"]["retained"]
        self.assertEqual((t["exact"], t["possible"], t["unmatched_previous"]), (1, 1, 1))
        self.assertAlmostEqual(t["recall"], 1/3)
        self.assertEqual(t["evidence_recall"], 1)

    def test_two_views_match_independently_and_relation_is_binding(self):
        old = report(stage(claim(1), claim(2, "Clay", status="conditional"), claim(3, "Ice")))
        new = report(stage(claim(7, status="excluded"), claim(8, "Clay"), claim(9, "Ice", "owns")))
        data = review.compare(old, new)
        self.assertEqual(data["totals"]["proposed"]["exact"], 2)
        self.assertEqual(data["totals"]["retained"]["exact"], 0)
        self.assertEqual(data["totals"]["retained"]["previous"], 2)
        self.assertEqual(data["totals"]["retained"]["new"], 2)
        self.assertEqual(data["totals"]["retained"]["possible"], 0)

    def test_renames_are_suggestions_and_never_increase_recall(self):
        old = report(stage(claim(1, "Photography"), claim(2, "Photography")))
        new = report(stage(claim(4, "Photograpy")))
        t = review.compare(old, new)["totals"]["proposed"]
        self.assertEqual(t["recall"], 0)
        self.assertEqual(t["possible"], 1)
        self.assertEqual(t["unmatched_previous"], 1)

    def test_observation_numbers_alone_and_prior_testimony_do_not_count(self):
        answer = "Earlier simulated answer 2 · Same wording"
        missing = "Unresolved observation reference 44"
        old = report(stage(claim(1, support=[ROW, ROW, OTHER, answer, missing])), stage(source="health"))
        new = report(stage(claim(2, "Walking", support=[ROW + " changed", answer, missing], against=[OTHER])),
                     stage(claim(3, support=[ROW]), source="health"))
        data = review.compare(old, new)
        t = data["totals"]["retained"]
        self.assertEqual((t["previous_rows"], t["shared_rows"], t["new_rows"]), (2, 1, 3))
        self.assertEqual(t["evidence_recall"], .5)
        self.assertEqual(t["exact"], 0)
        self.assertIsNone(data["stages"][1]["proposed"]["recall"])

    def test_yes_path_vs_all_nodes_distinguishes_labels_from_identity(self):
        wire = dict(root=6, nodes=[node(6, "Start?", 5, 4, 3, 4),
                    node(5, "Build?", 2, 0), node(4, " build? ", 2, 1),
                    node(3, "Save?", skip=1), node(2, "Shape?"), node(1, "Draw?")])
        data = review.branches(wire)
        self.assertEqual(data["distinct_questions"], 5)
        self.assertEqual(data["yes"], dict(nodes=3, eligible=2, different=1, one_ends=1, same_wording=1))
        self.assertEqual(data["reachable"],
                         dict(nodes=6, eligible=3, different=2, one_ends=1, same_wording=1))
        self.assertEqual(data["paths"], 34)

    def test_bad_graph_and_stage_alignment_fail_closed(self):
        for wire in (dict(root=1, nodes=[node(1, "A?", 1)]),
                     dict(root=0, nodes=[node(1, "B?")]),
                     dict(root=1, nodes=[node(1, "B?", 2)]),
                     dict(root=1, nodes=[node(1, "B?"), node(1, "C?")])):
            with self.assertRaises(ValueError):
                review.branches(wire)
        old = report(stage())
        for new in (report(stage(retained=1)), report(stage(source="other")),
                    report(stage(seconds=float("nan"))), report(stage(claim(1), claim(1)))):
            with self.assertRaises(ValueError):
                review.compare(old, new)

    def test_live_and_recheck_are_explicit_and_missing_clocks_are_unknown(self):
        old = report(stage(), stage(source="combined", seconds=122), recheck=True)
        new = report(stage(ready_seconds=5, first_seconds=None),
                     stage(source="combined", ready_seconds=45, first_seconds=1))
        with self.assertRaises(ValueError):
            review.compare(old, new)
        t = review.compare(old, new, "recheck-v2")["totals"]
        self.assertEqual(t["previous"]["seconds"], 125.5)
        self.assertIsNone(t["previous"]["ready_seconds"])
        self.assertEqual(t["new"]["ready_seconds"], 50)
        self.assertEqual(t["new"]["median_source_ready_seconds"], 5)
        self.assertIsNone(t["new"]["first_seconds"])
        self.assertEqual(t["new"]["abstentions"], 2)
        self.assertIsNone(t["retained"]["evidence_recall"])

    def test_private_cli_html_csv_and_metrics(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "comparison"
            sample = report(stage(claim(1, "<img src='x'>", support=[ROW]), name=" =1+1"))
            path = root / "report.json"
            path.write_text(json.dumps(sample))
            folder.mkdir()
            stale = folder / "Comparison.html"
            stale.touch()
            stale.chmod(0o644)
            with redirect_stdout(StringIO()):
                review.main([str(path), str(path), str(folder)])
            files = {p.name: p for p in folder.iterdir()}
            self.assertEqual(set(files), {"Comparison.html", "Comparison.csv", "comparison.json"})
            for file in files.values():
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                self.assertNotIn("synthetic secret", file.read_text())
            page = stale.read_text()
            self.assertIn("default-src 'none'", page)
            self.assertIn("&lt;img", page)
            self.assertNotIn("<img", page)
            self.assertNotIn("<script", page)
            self.assertNotIn("img", files["comparison.json"].read_text())
            parsed = json.loads(files["comparison.json"].read_text())
            self.assertEqual(parsed["totals"]["proposed"]["recall"], 1)
            rows = list(csv.DictReader(StringIO(files["Comparison.csv"].read_text(encoding="utf-8-sig"))))
            self.assertTrue(rows[0]["name"].startswith("'"))
            self.assertEqual(rows[-1]["name"], "Total")
            self.assertEqual(rows[-1]["new_yes_nodes"], "0")
            self.assertEqual(rows[-1]["previous_ready_seconds"], "")

    def test_cli_refuses_to_replace_input_with_metrics(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            path = root / "comparison.json"
            sample = json.dumps(report(stage()))
            path.write_text(sample)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                review.main([str(path), str(path), str(root)])
            self.assertEqual(path.read_text(), sample)
            self.assertEqual(list(root.iterdir()), [path])

    def test_partial_separates_paired_stages_from_whole_attempt(self):
        old = report(stage(claim(1), cost=.25),
                     stage(claim(2, "Unpaired"), source="gallery", name="Art <study>",
                           wire=dict(root=1, nodes=[node(1, "Exhibit?")]), seconds=5, cost=.3),
                     stage(source="notes", seconds=12, cost=.1))
        new = report(stage(claim(3), seconds=2, cost=.1, ready_seconds=2.1))
        data = review.compare(old, new, partial=incomplete(secret="unused detail"))
        expected = review.compare(report(old["stages"][0]), new)
        self.assertEqual(data["totals"], expected["totals"])
        self.assertEqual(data["stages"], expected["stages"])
        usage = data["partial"]
        self.assertEqual(usage["unpaired_sources"], ["gallery", "notes"])
        self.assertEqual(usage["previous_full"], dict(cost=.65, seconds=20.5))
        self.assertEqual(usage["new_including_incomplete"], dict(cost=.52, estimated_seconds=10.25))
        self.assertNotIn("unused detail", json.dumps(data))
        page = review.render(data, old, new)
        for text in ("Partial comparison", "Paired stages only", "Art &lt;study&gt;", "2,274",
                     "10.25 s", "20.50 s", "$0.520000", "$0.650000", "estimate from hold to status"):
            self.assertIn(text, page)
        for text in ("Across all stages", "Unpaired", "Exhibit?"):
            self.assertNotIn(text, page)

    def test_partial_requires_explicit_prefix_and_valid_next_request(self):
        old, new = report(stage(), stage(source="gallery"), stage(source="notes")), report(stage())
        with self.assertRaises(ValueError):
            review.compare(old, new)
        for wrong in (old, report(stage(source="gallery")), report(stage(), stage(source="shop"))):
            with self.assertRaises(ValueError):
                review.compare(old, wrong, partial=incomplete())
        for bad in ({}, incomplete(source="notes"), incomplete(status="complete"), incomplete(cost=-1),
                    incomplete(seconds=-1), incomplete(seconds=True), incomplete(cost=float("inf")),
                    incomplete(input_tokens=1.5), incomplete(input_tokens=-1), incomplete(output_tokens=True),
                    incomplete(output_tokens=-1)):
            with self.assertRaises(ValueError):
                review.compare(old, new, partial=bad)
        with self.assertRaises(ValueError):
            review.compare(report(stage(), stage(source="gallery", cost=-1)), new, partial=incomplete())

    def test_partial_cli_includes_usage_only_on_csv_summary(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            old, new, status = (root / f"{name}.json" for name in ("old", "new", "status"))
            old.write_text(json.dumps(report(stage(), stage(source="gallery", name="=hidden"))))
            new.write_text(json.dumps(report(stage())))
            status.write_text(json.dumps(incomplete()))
            folder = root / "out"
            args = [str(old), str(new), str(folder), "--partial", str(status)]
            with redirect_stdout(StringIO()):
                review.main(args)
            metrics = json.loads((folder / "comparison.json").read_text())
            self.assertEqual(metrics["partial"]["paired_stages"], 1)
            table = (folder / "Comparison.csv").read_text(encoding="utf-8-sig")
            rows = list(csv.DictReader(StringIO(table)))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["incomplete_status"], "")
            self.assertEqual(rows[1]["name"], "Paired stages only")
            self.assertEqual(rows[1]["incomplete_status"], "incomplete")
            self.assertEqual(rows[1]["incomplete_name"], "'=hidden")
            self.assertEqual(rows[1]["new_seconds"], "3.5")
            self.assertEqual(rows[1]["new_including_incomplete_estimated_seconds"], "11.75")
            self.assertEqual(rows[1]["previous_full_seconds"], "7.0")
            self.assertIn("Partial comparison", (folder / "Comparison.html").read_text())
            self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in folder.iterdir()))


if __name__ == "__main__":
    main()
