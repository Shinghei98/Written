"""Synthetic interview topics, independent of the local research database."""

import copy
import unittest

from written_ontology.model_v0.feedback import replay
from written_ontology.research_v02.questions import build_topics


def _review(*titles):
    return {
        "schema": "written-review-v1",
        "participant_id": "P01",
        "run_id": "example",
        "queue": [],
        "claims": [
            {
                "id": f"C{i}",
                "label": text,
                "kind": "interest",
                "ids": ["E1"],
                "rank": i,
                "confidence": "supported",
                "features": {
                    "independent_events": 1,
                    "unknown_event_count": 0,
                    "source_families": 1,
                },
            }
            for i, text in enumerate(titles, 1)
        ],
        "evidence": [
            {
                "id": "E1",
                "action": "Ordered",
                "source": "shop",
                "context": "Paper",
                "private": "omit",
            }
        ],
    }


def _prior(label, truth="true", **fields):
    return {
        "label": label,
        "kind": "interest",
        "truth": truth,
        "priority": False,
        "importance": None,
        **fields,
    }


class ResearchQuestionsTests(unittest.TestCase):
    def test_review_history_stays_separate_from_interview_hypotheses(self):
        review = _review("Poster printing", "Letterpress", "Painting", "Drawing")
        events = []

        def emit(action, key, **fields):
            events.append(
                {
                    "event_id": str(len(events)),
                    "claim_id": key,
                    "surface": "list",
                    "action": action,
                    "at": "2026-01-01T12:00:00Z",
                    **fields,
                }
            )

        for pos, (claim, answer) in enumerate(
            zip(review["claims"], ["correct", "no", "skip", "hide"], strict=True), 1
        ):
            key = claim["id"]
            exposure = str(len(events))
            emit(
                "shown",
                key,
                label=claim["label"],
                kind="interest",
                position=pos,
                exposure_id=exposure,
            )
            fields = (
                {"label": "A poster workshop", "kind": "experience"}
                if answer == "correct"
                else {}
            )
            emit(answer, key, exposure_id=exposure, **fields)
        emit("add", "U-p", label="Folding books", kind="interest")
        states = replay(review, events)
        original = copy.deepcopy((review, states))
        result = build_topics(review, states, {"topics": "Letterpress\nFolding books"})
        self.assertEqual((review, states), original)
        self.assertEqual(set(result["queue"]), {"C1", "C2", "U-p"})
        by_id = {t["id"]: t for t in result["topics"]}
        self.assertEqual(set(by_id), set(states))
        self.assertEqual(by_id["C1"]["label"], "A poster workshop")
        self.assertIn("Poster printing", by_id["C1"]["prompt"])
        self.assertFalse(by_id["C1"]["evidence"])
        self.assertFalse(by_id["U-p"]["evidence"])
        self.assertNotIn("private", by_id["C2"]["evidence"][0])
        self.assertIn("reference_conflict", result["signals"]["C2"])
        self.assertIn("added", result["signals"]["U-p"])
        self.assertNotIn("rejected", result["signals"]["C3"])
        self.assertNotIn("rejected", result["signals"]["C4"])
        self.assertTrue(
            all(
                set(topic) == {"id", "label", "kind", "evidence", "prompt"}
                for topic in by_id.values()
            )
        )

    def test_topic_lines_are_local_questions_not_assertions(self):
        review = _review("A workshop in etching", "Sewing", "C++", "Pottery")
        states = replay(review, [])
        states["C1"].update(truth="true", review="yes")
        context = {
            "original": "Do not extract terms from this sentence",
            "reflection": {"missing": "Do not assume this is a term"},
            "topics": "ETCHING\nsewing\n  花道  \n花道\nC#\nPotter\n\n",
        }
        result = build_topics(review, states, context)
        self.assertEqual(result, build_topics(review, states, context))
        extras = [t for t in result["topics"] if t["kind"] == "reference"]
        self.assertEqual([t["label"] for t in extras], ["花道", "C#", "Potter"])
        self.assertIn("reference_mention", result["signals"]["C1"])
        self.assertIn("reference_match", result["signals"]["C2"])
        self.assertTrue(
            all(t["id"].startswith("R-") and not t["evidence"] for t in extras)
        )
        other = build_topics(dict(review, participant_id="P02"), states, context)
        self.assertTrue(all(t["id"] not in other["signals"] for t in extras))
        self.assertEqual(states["C2"]["truth"], "unknown")

    def test_changes_require_explicit_unambiguous_matching_answers(self):
        review = _review("A", "B", "B", "C", "D", "E")
        states = replay(review, [])
        for k in ("C1", "C2", "C3", "C5", "C6"):
            states[k].update(truth="false", review="no")
        previous = [
            _prior(s)
            for s in ("A", "B", "C", "D", "D", "Previous topic", "Another topic")
        ]
        previous.extend(
            [
                _prior("E", kind="experience"),
                _prior("Never", "false"),
                _prior("Unsure", "unknown"),
                _prior("Omit", hidden=True),
            ]
        )
        result = build_topics(review, states, {"topics": "Another topic"}, previous)
        changed = [
            i for i, flags in result["signals"].items() if "changed_answer" in flags
        ]
        self.assertEqual(changed, ["C1"])
        self.assertEqual(result["queue"][0], "C1")
        extras = {t["label"]: t for t in result["topics"] if t["kind"] == "reference"}
        self.assertEqual(set(extras), {"Previous topic", "Another topic"})
        self.assertEqual(
            result["signals"][extras["Another topic"]["id"]],
            ["reference_only", "prior_topic"],
        )

    def test_mixed_queue_guards_against_an_overrepresented_signal(self):
        review = _review(*(f"Topic {i}" for i in range(30)))
        states = replay(review, [])
        for i in range(1, 24):
            states[f"C{i}"].update(truth="false", review="no")
        states["C24"].update(priority=True, truth="true", review="yes")
        review["claims"][-1]["features"].update(independent_events=2, source_families=2)
        review["claims"][-2]["features"].update(unknown_event_count=1)
        result = build_topics(review, states, {"topics": "One extra topic"})
        self.assertEqual(len(set(result["queue"])), 12)
        self.assertIn("C24", result["queue"])
        self.assertIn("starred_below_top", result["signals"]["C24"])
        self.assertIn("C30", result["queue"])
        self.assertIn("C25", result["queue"])
        self.assertNotIn("single_event", result["signals"]["C29"])
        self.assertTrue(any(t.startswith("R-") for t in result["queue"]))
        self.assertFalse(build_topics(review, states, None, limit=0)["queue"])
        with self.assertRaises(ValueError):
            build_topics(review, states, None, limit=-1)
