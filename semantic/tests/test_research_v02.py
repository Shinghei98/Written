"""Complete offline study tests using a fictional printmaking example."""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from written_ontology.model_v0.intake import encode, freeze, read
from written_ontology.model_v0.store import connect, packet
from written_ontology.model_v0.store import prepare as legacy
from written_ontology.research_v02.pages import notebook, overview
from written_ontology.research_v02.records import REFLECTION, latest, session
from written_ontology.research_v02.results import _current, receive, refresh
from written_ontology.research_v02.study import init, lock, prepare

FEED = Path(__file__).resolve().parents[1] / "fixtures/model_v0/reader-feed.json"
NOW = datetime.now(UTC)


def at(sec):
    return (NOW + timedelta(seconds=sec)).isoformat()


def context(topics="Paper marbling", n=1, wave="baseline", sec=1):
    return {
        "schema": "written-context-v2",
        "participant_id": f"DATA-{n}",
        "wave": wave,
        "at": at(sec),
        "timing": "before",
        "topics": topics,
        "original": "  我喜欢印刷\n" + ("🌙" * 2000) + "   ",
        "reflection": {k: "" for k in REFLECTION},
    }


def vote(folder, action="no", key="C0002"):
    with connect(folder / "model") as db:
        review = packet(db)
    claim = next(c for c in review["claims"] if c["id"] == key)
    fields = {"claim_id": key, "surface": "list", "exposure_id": "seen", "at": at(5)}
    shown = {
        **fields,
        "event_id": "seen",
        "action": "shown",
        "position": claim["rank"],
        "kind": claim["kind"],
        "label": claim["label"],
    }
    response = {**fields, "event_id": "response", "action": action}
    return {
        **{k: review[k] for k in ("participant_id", "run_id", "packet_id")},
        "schema": "written-feedback-v1",
        "events": [shown, response],
    }


def answers(folder, sec=10):
    with session(folder) as db:
        issued, _ = _current(db)
    return {
        **{k: issued[k] for k in ("participant_id", "wave", "run_id", "packet_id")},
        "schema": "written-interview-answers-v2",
        "at": at(sec),
        "answers": [
            {
                "id": "C0002",
                "accuracy": "partial",
                "importance": 1,
                "engagement": "passive",
                "time": "past",
                "relationship": "experience",
                "conversation": "medium",
                "explanation": "  I was helping someone.\n </script>🌙",
                "errors": ["attribution", "overweighted"],
                "other": "gift research",
            }
        ],
        "connections": [
            {
                "topics": ["C0002", "C0001"],
                "origin": "participant",
                "verdict": "uncertain",
                "explanation": "Could be the appeal of tactile work.",
            }
        ],
    }


class StudyTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "study"
        self.frozen = self.work / "frozen"
        init(self.root)
        freeze(FEED, self.frozen)

    def baseline(self):
        folder = prepare(self.root, 1, self.frozen)
        refresh(folder)
        return folder

    def test_context_is_verbatim_and_never_enters_scoring(self):
        doc = context()
        folder = receive(self.root, doc)
        receive(self.root, {**doc, "at": at(2)})
        with session(folder) as db:
            self.assertEqual(latest(db), doc)
            self.assertEqual(
                db.execute("SELECT count(*) FROM research.context_answer").fetchone()[
                    0
                ],
                1,
            )
        self.baseline()
        with connect(folder / "model") as db:
            self.assertEqual(
                packet(db), legacy(self.frozen, self.work / "control", "DATA-1")
            )
        self.assertNotIn("Paper marbling", (folder / "model/review.html").read_text())
        self.assertNotIn("linocut", (folder / "context.html").read_text())
        self.assertFalse((folder / "interview.html").exists())
        self.assertEqual((folder / "responses.sqlite3").stat().st_mode & 0o077, 0)

    def test_interview_followup_and_metrics(self):
        f = self.baseline()
        receive(self.root, context("Missing <script>alert(0)</script>"))
        receive(self.root, vote(f))
        text = (f / "interview.html").read_text()
        self.assertNotIn("<script>alert(0)", text)
        self.assertNotIn("我喜欢印刷", text)
        data = json.loads(re.search(r'id="packet">(.+?)</script>', text, re.DOTALL)[1])
        self.assertNotIn("signals", data)
        self.assertTrue(any(t["kind"] == "reference" for t in data["topics"]))
        doc = answers(f)
        receive(self.root, doc)
        receive(self.root, doc)
        receive(self.root, {**doc, "at": at(20)})
        with session(f) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM research.response").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute(
                    "SELECT explanation FROM research.discrepancy_explanation"
                ).fetchone()[0],
                doc["answers"][0]["explanation"],
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM research.connection_topic").fetchone()[
                    0
                ],
                2,
            )
            self.assertEqual(
                db.execute("PRAGMA research.foreign_key_check").fetchall(), []
            )
        m = read(f / "model/benchmark.json")
        self.assertEqual(m["research"]["conflicting_answers"], ["C0002"])
        self.assertEqual(m["research"]["verdicts"], {"uncertain": 1})
        self.assertEqual(m["research"]["high_rank_low_rating"], 1)
        self.assertEqual(m["all"]["false"], 1)
        notebook(f)
        overview(self.root)
        self.assertIn("&lt;/script&gt;", (f / "notebook.html").read_text())
        for file in [self.root / "index.html", self.root / "study-summary.json"]:
            self.assertNotIn("helping someone", file.read_text())
        self.assertEqual(len(read(self.root / "study-summary.json")["cases"]), 1)
        self.assertIn("interview.html", (self.root / "index.html").read_text())

    def test_invalid_imports_do_not_partial_write(self):
        f = self.baseline()
        receive(self.root, vote(f))
        doc = answers(f)
        a = doc["answers"][0]
        b = doc["connections"][0]
        patches = [
            {"wave": "month1"},
            {"participant_id": "DATA-2"},
            {"packet_id": "wrong"},
            {"run_id": "wrong"},
            {"answers": [a, a]},
        ]
        patches += [
            {"answers": [{**a, **bad}]}
            for bad in (
                {"id": "unknown"},
                {"importance": False},
                {"importance": 6},
                {"time": "forever"},
                {"errors": ["fake"]},
                {"explanation": None},
            )
        ]
        patches += [
            {"connections": [{**b, **bad}]}
            for bad in (
                {"topics": ["C0001", "missing"]},
                {"topics": ["C0001"]},
                {"topics": ["C0001", "C0001"]},
                {"origin": "someone"},
                {"verdict": "sure"},
                {"explanation": ""},
            )
        ]
        for change in patches:
            with (
                self.subTest(change=change),
                self.assertRaises((ValueError, TypeError)),
            ):
                receive(self.root, {**doc, **change})
        with session(f) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM research.response").fetchone()[0], 0
            )

    def test_response_revisions_and_archive_late_return(self):
        f = self.baseline()
        receive(self.root, context())
        receive(self.root, vote(f))
        a = answers(f)
        receive(self.root, a)
        receive(self.root, {**a, "connections": [], "at": at(11)})
        receive(self.root, {**a, "at": at(12)})
        with self.assertRaises(ValueError):
            receive(self.root, {**a, "answers": [], "at": at(9)})
        receive(self.root, context("Calligraphy", sec=16))
        receive(self.root, {**a, "at": at(17), "connections": []})
        m = read(f / "model/benchmark.json")["research"]
        self.assertEqual(m["archived_responses"], 4)
        self.assertEqual(m["answers"], 0)
        self.assertNotEqual(m["interview_id"], a["packet_id"])

    def test_only_matched_ratings_compare_across_visits(self):
        f = self.baseline()
        receive(self.root, vote(f, "yes"))
        receive(self.root, answers(f))
        second = prepare(self.root, 1, wave="month1", operation="revisit")
        receive(self.root, vote(second, "yes"))
        self.assertEqual(refresh(second)["research"]["changes"], {})
        doc = answers(second)
        doc["answers"][0].update(importance=5, time="current")
        receive(self.root, doc)
        self.assertEqual(
            refresh(second)["research"]["changes"],
            {"C0002": {"importance": [1, 5], "time": ["past", "current"]}},
        )
        notebook(second)
        self.assertIn("1 → 5", (second / "notebook.html").read_text())

    def test_followup_answers_cannot_modify_first_run(self):
        f = self.baseline()
        receive(self.root, vote(f, "yes"))
        old = read(f / "model/benchmark.json")
        second = prepare(self.root, 1, wave="month1", operation="revisit")
        second_vote = vote(second)
        receive(self.root, second_vote)
        m = read(second / "model/benchmark.json")
        self.assertNotEqual(m["run_id"], old["run_id"])
        self.assertEqual(m["research"]["signals"]["changed_answer"], 1)
        self.assertEqual(old, read(f / "model/benchmark.json"))
        self.assertEqual(m["research"]["operation"], "revisit")
        fresh = read(FEED)
        fresh["snapshot"] = "2026-09-01"
        fresh["evidence"][0]["stable_id"] = "new-booking"
        freeze_data = self.work / "update"
        p = self.work / "new.json"
        p.write_text(encode(fresh))
        freeze(p, freeze_data)
        last = prepare(self.root, 1, freeze_data, wave="month3")
        self.assertEqual(refresh(last)["research"]["prior_wave"], "month1")
        with self.assertRaises(FileExistsError):
            prepare(self.root, 1, wave="month3", operation="revisit")

    def test_attach_preserves_historical_database(self):
        case = self.work / "original"
        legacy(self.frozen, case, "DATA-1")
        old = (case / "case.sqlite3").read_bytes()
        with self.assertRaises(ValueError):
            prepare(self.root, 2, case, operation="attach")
        f = prepare(self.root, 1, case, operation="attach")
        receive(self.root, vote(f))
        self.assertEqual((case / "case.sqlite3").read_bytes(), old)
        with self.assertRaises(ValueError):
            prepare(self.root, 2, self.frozen)

    def test_holdout_requires_frozen_protocol_and_independent_inputs(self):
        self.assertFalse((self.root / "DATA-21/baseline/context.html").exists())
        with self.assertRaises(ValueError):
            receive(self.root, context(n=21))
        with self.assertRaises(ValueError):
            prepare(self.root, 21, self.frozen)
        lock(self.root, "synthetic-reader", "demo-1")
        with self.assertRaises(FileExistsError):
            lock(self.root, "new", "demo-2")
        with self.assertRaises(ValueError):
            receive(self.root, context(n=21, sec=-500))
        f = prepare(self.root, 21, self.frozen)
        self.assertTrue(refresh(f)["research"]["lock"])
        with (
            patch("written_ontology.research_v02.study.WEIGHTS_SHA256", "changed"),
            self.assertRaises(ValueError),
        ):
            refresh(f, context(n=21, sec=600))
        data = read(FEED)
        data["packets"][0]["claims"][0]["reason"] = (
            "A different wording on the same evidence."
        )
        file = self.work / "reworded.json"
        file.write_text(encode(data))
        freeze(file, self.work / "reword")
        with self.assertRaisesRegex(ValueError, "already included"):
            prepare(self.root, 22, self.work / "reword")

    def test_holdout_reader_mismatch(self):
        lock(self.root, "different", "v3")
        with self.assertRaisesRegex(ValueError, "Reader"):
            prepare(self.root, 21, self.frozen)
        self.assertFalse((self.root / "DATA-21/baseline/model").exists())
