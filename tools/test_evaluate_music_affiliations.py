"""Offline scorer checks only. No inference or shared catalogue access."""
import json
from unittest import TestCase

from evaluate_music_affiliations import GOLD, INPUTS, benchmark_job, from_reply, score


def identified(*works):
    return {"status": "identified", "works": list(works)}


class MusicAffiliationEvaluation(TestCase):
    def test_request_has_no_answers_and_reply_uses_global_positions(self):
        job = benchmark_job()
        self.assertNotIn("Netflix", job.prompt())
        self.assertNotIn("Portal", job.prompt())
        self.assertEqual(job.task, "fusion")
        self.assertEqual(len(job.cards), 10)
        n = next(i for i, c in enumerate(job.cards, 1) if "Ellen McLain" in c["context"])
        from test_composition_contract import finding
        raw = dict(findings=[finding("interest_work", "Portal", n)])
        answers = from_reply(raw)
        self.assertEqual(answers["m01"]["works"][0]["name"], "Portal")
        self.assertEqual(score(answers)["hits"],1)
        self.assertEqual(score(answers)["coverage"], .1)
        self.assertEqual(from_reply(dict(findings=[])), {})

    def test_separate_inputs_and_sourced_answers_cover_all_media(self):
        inputs = json.loads(INPUTS.read_text(encoding="utf-8"))
        gold = json.loads(GOLD.read_text(encoding="utf-8"))
        self.assertEqual(inputs.keys(), gold.keys())
        self.assertTrue(all(row.keys() <= {"artist", "title", "composer"} for row in inputs.values()))
        self.assertEqual({r["medium"] for r in gold.values() if r["work"]},
                         {"anime", "game", "movie", "musical", "tv"})
        for row in gold.values():
            if row["work"]:
                self.assertTrue(row["sources"])
            else:
                self.assertTrue(row["synthetic"])
        answers = {k: identified(r["work"]) if r["work"] else {"status": "none_known"}
                   for k, r in gold.items()}
        result = score(answers)
        for metric in ("precision", "recall", "consistency", "coverage", "decided_coverage"):
            self.assertEqual(result[metric], 1)

    def test_wrong_homonym_and_extra_link_cost_precision(self):
        result = score({"m01": identified("Portal", "Portal"),
                        "m04": identified("Scream VI", "Portal"), "m09": identified("Portal"),
                        "m08": identified("PORTAL"), "m05": {"status": "uncertain"}})
        self.assertEqual(result["precision"], 3 / 5)
        self.assertEqual(result["recall"], 3 / 8)
        self.assertEqual(result["consistency"], .5)
        self.assertEqual(result["coverage"], .5)
        self.assertEqual(result["decided_coverage"], .4)
        self.assertEqual(result["uncertain"], ["m05"])
        self.assertIn(("m05", "The Witcher"), result["missed"])
        self.assertIn(("m09", "Portal"), result["unexpected"])

    def test_work_can_match_even_if_metadata_differs(self):
        result = score({"m02": identified(dict(name="鬼滅の刃", medium="movie", relation="ending"))})
        self.assertEqual(result["hits"], 1)
        self.assertEqual(result["metadata_mismatches"],
                         [["m02", "medium", "movie", "anime"], ["m02", "relation", "ending", "opening"]])

    def test_missing_or_malformed_answers_cannot_pass(self):
        result = score({})
        self.assertIsNone(result["precision"])
        self.assertEqual((result["recall"], result["consistency"], result["coverage"]), (0, 0, 0))
        for case in ({"invalid": identified("Work")}, {"m01": identified()},
                     {"m01": {"status": "none_known", "works": ["Work"]}},
                     {"m01": identified({"name": ""})}):
            with self.assertRaises(ValueError):
                score(case)
