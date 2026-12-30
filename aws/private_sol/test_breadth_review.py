"""Offline synthetic exports only. No project data, real votes, or provider."""
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

import breadth_review as review


def stage(source, version, empty=False):
    first = dict(id=9, question="Have you visited " + version + "?", why="Several bookings.",
                 next=dict(yes=2, favourite=2, no=6, skip=0))
    finish = dict.fromkeys(review.CHOICES, 0)
    second = dict(id=2, question="Do you go regularly?", why="Past trip.", next=finish)
    other = dict(id=6, question="Do you enjoy hiking?", why="Trail guides.", next=finish)
    wire = dict(root=0, nodes=[]) if empty else dict(root=9, nodes=[second, first, other])
    claims = [dict(id=i, subject="Subject " + str(i), relation=relation, status=status,
                   support=[f"Row {i} · Record"], against=[]) for i, relation, status in (
                       (1, "interest", "unresolved"), (2, "interest", "unresolved"),
                       (3, "habit", "confirmed"), (4, "habit", "conditional"),
                       (5, "experience", "excluded"))]
    return dict(source=source, name=source.title(), retained=3, claims=claims, wire=wire,
                cost=7, seconds=12)


class Review(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.dest = root / "trial"
        self.old = root / "adaptive"
        self.prior = root / "consolidated"
        for folder in (self.dest, self.old, self.prior):
            folder.mkdir(mode=0o700)
        self.enterContext(patch.object(review, "DEST", self.dest))
        self.enterContext(patch.object(review, "CONSOLIDATED", self.prior))
        self.enterContext(patch.object(review.adaptive, "DEST", self.old))
        previous = self.export(self.old, "partial-")
        self.export(self.prior)
        self.save("sample.json", review.draw(previous), self.prior)

    def save(self, name, obj, folder=None):
        (folder or self.dest).joinpath(name).write_text(json.dumps(obj))

    def export(self, folder, prefix=""):
        runs = [stage("shop", folder.name), stage("travel", folder.name, empty=True)]
        if not prefix:
            runs.append(stage("combined", folder.name))
        wires = [dict(r["wire"], source=r["source"], ticket="secret", revision="do-not-share")
                 for r in runs]
        self.save(prefix + "wire.json", wires, folder)
        self.save(prefix + "report.json", dict(stages=runs), folder)
        return dict(stages=runs)

    def judge(self, prefix=""):
        items = review.read(self.dest / (prefix + "blind.json"))["items"]
        assignments = review.read(self.dest / "review-key.json")
        for reviewer in (1, 2):
            rows = []
            for item in items:
                src = item["source"]
                idx = {name: letter for letter, name in zip("ABC", assignments[src])}
                tie = "=".join(idx.values())
                preferred = ">".join(idx[k] for k in ("breadth", "consolidated", "adaptive") if k in idx)
                if src == "travel":
                    preferred = tie
                rows.append(dict(source=src, opening=preferred, overall=tie if reviewer == 2 else preferred,
                                 reason="Choice | <details>"))
            self.save(prefix + f"judge-{reviewer}.json", rows)
        for suffix in ("a", "c"):
            name = prefix + "retention-" + suffix
            previous = review.read(self.dest / (name + ".json"))["previous"]
            rows = [dict(source=s, previous=row[0], current={1: 1, 2: 1, 3: 0}[row[0]],
                         rating={1: "same", 2: "related", 3: "missing"}[row[0]])
                    for s, group in previous.items() for row in group]
            self.save(name + "-check.json", rows)

    def test_frozen_prior_samples_reuse_previous_ids_and_ignore_new_inventory(self):
        saved = review.sample()
        self.assertEqual(saved["adaptive"], review.read(self.prior / "sample.json"))
        self.assertEqual(saved["consolidated"]["population"], 6)
        self.assertTrue(all(s != "combined" and k <= 3 for s, k in saved["consolidated"]["sample"]))
        self.export(self.dest)
        self.assertEqual(saved, review.sample())
        report = review.read(self.prior / "report.json")
        report["stages"][0]["claims"][1]["subject"] = "Unfrozen correction"
        self.save("report.json", report, self.prior)
        with self.assertRaises(ValueError):
            review.sample()

    def test_partial_then_complete_same_mask_all_routes_and_separate_personality(self):
        review.sample()
        self.export(self.dest, "partial-")
        self.assertEqual(review.prepare(True)["comparisons"], {"adaptive": 6, "consolidated": 6})
        self.judge("partial-")
        partial = review.score(True)
        self.assertNotIn("personality", partial["recall"])
        self.export(self.dest)
        self.assertEqual(review.prepare()["comparisons"], {"adaptive": 6, "consolidated": 9})
        blind = review.read(self.dest / "blind.json")
        self.assertEqual(blind["items"][:-1], review.read(self.dest / "partial-blind.json")["items"])
        self.assertEqual(set(blind["items"][-1]), {"source", "A", "B"})
        self.assertNotIn("do-not-share", review.encode(blind))
        self.assertNotIn('"cost"', review.encode(blind))
        self.assertNotIn('"support"', review.encode(blind))
        cards = blind["items"][0]["B"]
        self.assertEqual(len(cards), 3)
        self.assertEqual(cards[0]["next"], dict(yes=2, favourite=2, no=3, skip=0))
        self.assertEqual(cards[2]["question"], "Do you enjoy hiking?")
        self.judge()
        result = review.score()
        self.assertEqual(review.score(), result)
        for name in review.PREVIOUS:
            self.assertEqual(result["recall"][name], dict(same=2, related=2, missing=2))
            scores = result["usefulness"][name]
            self.assertEqual(scores["opening"], dict(New=1, Prior=0, Tie=1, Split=0))
            self.assertEqual(scores["overall"], dict(New=0, Prior=0, Tie=1, Split=1))
        self.assertEqual(result["recall"]["personality"], dict(same=1, related=1, missing=1))
        self.assertEqual(result["usefulness"]["personality"], dict(opening="New", overall="Split"))
        self.assertIn("&#124; &lt;details&gt;", (self.dest / "Usefulness.md").read_text())
        for name in ("blind.json", "retention-a.json", "retention-c.json", "Usefulness.md",
                     "Recall.md", "quality.json", "samples.json", "review-key.json"):
            self.assertFalse((self.dest / name).stat().st_mode & 0o077, name)

    def test_reject_missing_and_duplicate_claims_ambiguous_relation_and_reused_id(self):
        self.export(self.dest)
        review.sample()
        review.prepare()
        self.judge()
        packet = review.read(self.dest / "retention-a.json")
        rows = review.read(self.dest / "retention-a-check.json")
        for invalid in (rows[:-1], [rows[0]] * len(rows),
                        [dict(rows[0], current=999), *rows[1:]],
                        [dict(rows[0], current=3), *rows[1:]],
                        [dict(rows[0], previous=True), *rows[1:]],
                        [dict(rows[0], rating="missing"), *rows[1:]],
                        [rows[0], dict(rows[1], rating="same"), *rows[2:]]):
            with self.assertRaises(ValueError):
                review.matches(packet, invalid)

    def test_rank_validation_and_ties(self):
        item = dict(source="s", A=[], B=["card"], C=[])
        self.assertEqual(review.ranks("B > A=C", item), dict(A=1, B=0, C=1))
        for invalid in ("A>B>C", "C>B>A", "B>A", "B=A=A", "C=A=B>", "", "B>A=D", "tie"):
            with self.assertRaises(ValueError):
                review.ranks(invalid, item)

    def test_paired_follow_up_checks_the_same_sample_and_excludes_joint(self):
        review.sample()
        self.export(self.dest)
        review.prepare()
        self.judge()
        packet = review.read(self.dest / "retention-a.json")
        packet["current"] = review.inventory(dict(stages=review.baselines()["consolidated"][:-1]))
        self.save("retention.json", packet, self.prior)
        earlier = review.read(self.dest / "retention-a-check.json")
        earlier[0].update(rating="related")
        earlier[1].update(rating="same", current=2)
        self.save("retention-check.json", earlier, self.prior)
        result = review.score()
        self.assertEqual(result["recall"]["paired"], dict(both=1, gained=1, lost=1, neither=3))
        packet["previous"]["shop"][0][1] = "Unexpected baseline substitution"
        self.save("retention.json", packet, self.prior)
        with self.assertRaises(ValueError):
            review.score()

    def test_reject_wire_or_blind_packet_mismatch(self):
        self.export(self.dest)
        review.sample()
        wires = review.read(self.dest / "wire.json")
        self.save("wire.json", [dict(wires[0], root=0), *wires[1:]])
        with self.assertRaises(ValueError):
            review.prepare()
        self.save("wire.json", wires)
        review.prepare()
        self.save("blind.json", {"items": []})
        with self.assertRaises(ValueError):
            review.prepare()
