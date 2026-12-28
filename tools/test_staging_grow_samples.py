"""Check the frozen Grow exercise against the current student source list."""
import json
import re
import unittest

from tools import build_staging_grow_samples as grow


class StagingGrowSamples(unittest.TestCase):
    def setUp(self):
        self.sample = json.loads(grow.OUTPUT.read_text(encoding="utf-8"))

    def test_fixture_is_current_and_luna_only_extracts(self):
        self.assertEqual(grow.OUTPUT.read_text(encoding="utf-8"), grow.render())
        enrollment = (grow.ROOT / "Written/Services/CampusEnrollment.swift").read_text(encoding="utf-8")
        review = enrollment.split("struct CampusConnectionReview {")[1].split("var savesLogin")[0]
        keys = set(re.findall(r'^\s*"([a-z_]+)": "', review, re.MULTILINE))
        excluded = json.loads(re.search(r'!(\[.*?\]).contains\(source\)', review)[1])
        sources = self.sample["sources"]
        self.assertCountEqual([s["id"] for s in sources], keys.difference(excluded))
        self.assertEqual(len(self.sample["photos"]), 4)
        for photo in self.sample["photos"]:
            self.assertGreater(photo["durationMs"], 0)
            self.assertNotIn("pet", photo["card"])
        for s in [*sources, self.sample["photo"], *self.sample["photos"], self.sample["personality"]]:
            self.assertIn(s["claim"], s["evidence"])

    def test_photo_links_are_distinct_and_match_phone_branching(self):
        from tools.staging_photo_anchors import QUESTIONS

        review = self.sample["photoReview"]
        targets = review["targets"]
        self.assertEqual(review["minimum"], grow.gain.MIN_GAIN)
        self.assertEqual(len({v["text"] for v in targets.values()}), len(targets))
        self.assertTrue(all(yes > no for _, _, _, yes, no, _ in QUESTIONS))
        self.assertFalse({label for cue in targets.values() for label in cue["labels"] + cue["context"]}
                         & {"processing", "structure"})
        reached = set()
        # This same scan and transitions run in test_staging_device_checks.swift.
        observed = {"bread", "dessert", "pasta", "cards", "chess", "tennis", "basketball"}
        plan = {}
        for question in review["questions"]:
            ids = [edge["claim"] for edge in question["links"]]
            self.assertEqual(len(set(ids)), len(ids))
            self.assertGreaterEqual(len(ids), 2)
            self.assertNotIn(question["text"], {targets[t]["text"] for t in ids})
            reached.update(ids)
            eligible = [edge for edge in question["links"] if edge["claim"] in observed]
            if len(eligible) >= 2:
                plan[question["id"]] = eligible
        self.assertEqual(reached, set(targets))
        self.assertEqual(grow.gain.choose(plan, {}), "scan_cook")
        for answer, expected in (("yes", "scan_bake"), ("no", "scan_games"),
                                 ("skip", "scan_bake"), ("favourite", "scan_bake")):
            self.assertEqual(grow.gain.choose(plan, {"scan_cook": answer}), expected)
        self.assertEqual(grow.gain.choose(plan, {"scan_cook": "no", "scan_games": "yes"}), "scan_sports")

    def test_source_branches_and_global_anchors(self):
        roots = set()
        cards = self.sample["global"] + [p["card"] for p in self.sample["photos"]]
        for source in self.sample["sources"]:
            primary, detail = source["cards"]
            tree = source["tree"]
            self.assertEqual(primary["id"], tree["id"])
            roots.add(tree["id"])
            self.assertIsNone(tree["no"])
            for branch in ("yes", "skip"):
                self.assertEqual(tree[branch]["id"], detail["id"])
                self.assertTrue(all(tree[branch][a] is None for a in ("yes", "no", "skip")))
            cards.extend(source["cards"])
        self.assertEqual(len(cards), len({c["id"] for c in cards}))
        self.assertEqual(len(cards), len({c["text"] for c in cards}))
        self.assertEqual([c["id"] for c in cards if c.get("pet")], ["chewy_corgi"])
        triggers = {key for c in self.sample["global"] for key in c["requires"]}
        self.assertEqual(triggers, roots | {"photos", "photo_markets"})
        self.assertEqual(sum(not c["requires"] for c in self.sample["global"]), 2)
        for card in self.sample["global"]:
            if "chess" in card["text"] or "corgi" in card["text"]:
                key = "amazon_chess" if "chess" in card["text"] else "chewy_corgi"
                self.assertEqual(card["requires"], [key])
                self.assertIn(key, card["blockedBy"])
