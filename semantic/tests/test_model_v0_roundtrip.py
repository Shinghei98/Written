"""Synthetic tests only. No account, remote API, or live data are required."""

import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from written_ontology.model_v0.__main__ import find, refresh
from written_ontology.model_v0.benchmark import evaluate, grade_history, profile
from written_ontology.model_v0.intake import digest, encode, freeze, read
from written_ontology.model_v0.release import (
    VERSION,
    WEIGHTS,
    WEIGHTS_FILE,
    WEIGHTS_SHA256,
    load_weights,
)
from written_ontology.model_v0.store import (
    choose,
    connect,
    import_reference,
    import_review,
    packet,
    prepare,
)
from written_ontology.scoring import ScoringConfig
from written_ontology.source_policy import SOURCE_ACTION_WEIGHTS

FEED = Path(__file__).resolve().parents[1] / "fixtures/model_v0/reader-feed.json"
AT = "2026-05-29T01:02:03Z"


class Roundtrip(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.frozen = self.base / "frozen"
        self.case = self.base / "results/P01"

    def run_case(self, feed=None):
        path = FEED
        if feed is not None:
            path = self.base / "feed.json"
            path.write_text(encode(feed), encoding="utf-8")
        freeze(path, self.frozen)
        return prepare(self.frozen, self.case, "P01")

    def test_end_to_end(self):
        review = self.run_case()
        repeat = prepare(self.frozen, self.base / "copy", "P01")
        self.assertEqual(review, repeat)
        by_id = {row["id"]: row for row in review["claims"]}
        self.assertEqual(by_id["C0001"]["features"]["independent_events"], 1)
        self.assertEqual(by_id["C0002"]["features"]["source_families"], 2)
        self.assertEqual(by_id["C0003"]["confidence"], "tentative")
        with connect(self.case) as db:
            self.assertEqual(packet(db), review)
            self.assertEqual(len(find(db, "linocut")), 1)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(evaluate(db)["all"]["confirmation_rate"], None)
            self.assertFalse(any("stable_id" in e for e in review["evidence"]))
        with self.assertRaises(FileExistsError):
            prepare(self.frozen, self.case, "P01")
        self.assertEqual((self.case / "case.sqlite3").stat().st_mode & 0o077, 0)

    def test_release_is_fixed_and_matches_shared_baselines(self):
        self.assertEqual(VERSION, "written-model-v0.1")
        self.assertEqual(WEIGHTS["origin"], "hand-set")
        self.assertEqual(WEIGHTS["fusion"], asdict(ScoringConfig()))
        self.assertEqual(WEIGHTS["source_actions"], SOURCE_ACTION_WEIGHTS)
        with self.assertRaises(TypeError):
            WEIGHTS["importance"]["support"] = 1

    def test_unversioned_weight_change_is_rejected(self):
        edited = read(WEIGHTS_FILE)
        edited["importance"]["support"] = 0.9
        path = self.base / "altered.json"
        path.write_text(encode(edited), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Digest mismatch"):
            load_weights(path)

    def test_release_reproduces_the_synthetic_ranking(self):
        review = self.run_case()
        self.assertEqual(
            [
                (r["id"], r["rank"], r["support_score"], r["importance_score"])
                for r in review["claims"]
            ],
            [
                ("C0002", 1, 61.81, 61.33),
                ("C0001", 2, 37.99, 57.89),
                ("C0003", 3, 15.21, 22.2),
            ],
        )
        with connect(self.case) as db:
            self.assertEqual(evaluate(db)["weights_sha256"], WEIGHTS_SHA256)
            db.execute("DELETE FROM meta WHERE name='weights_sha256'")
            self.assertIsNone(evaluate(db)["weights_sha256"])

    def test_rejected_evidence(self):
        for change in (
            {"synthetic": True},
            {"origin": "fixture"},
            {"active": False},
            {"excluded": True},
            {"lifecycle_state": "withdrawn"},
            {"extra": {"removed": True}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                data = read(FEED)
                data["connections"][0].update(change)
                self.run_case(data)
        for change in (
            lambda d: d["connections"].pop(),
            lambda d: d["packets"][0]["claims"][0]["ids"].append("E5"),
            lambda d: d["packets"][0]["claims"][0].update(ids=[]),
            lambda d: d["evidence"][2].update(
                stable_id=d["evidence"][1]["stable_id"], event="other"
            ),
            lambda d: d.update(reference="secret"),
            lambda d: d["evidence"][1].update(is_excluded=True),
        ):
            data = read(FEED)
            change(data)
            with self.assertRaises(ValueError):
                self.run_case(data)

    def test_only_reader_inputs_can_affect_ranking(self):
        feed = read(FEED)
        feed["evidence"].append(
            dict(feed["evidence"][0], id="E8", stable_id="other", event="other")
        )
        with self.assertRaisesRegex(ValueError, "outside the reader assignments"):
            self.run_case(feed)
        feed = read(FEED)
        feed["connections"][0].pop("active")
        with self.assertRaisesRegex(ValueError, "eligible source connections"):
            self.run_case(feed)

    def test_seal_and_history_checks(self):
        freeze(FEED, self.frozen)
        target = self.frozen / "predictions.json"
        self.assertEqual(target.stat().st_mode & 0o222, 0)
        tampered = self.base / "tampered"
        tampered.write_bytes(target.read_bytes() + b" ")
        tampered.replace(target)
        with self.assertRaisesRegex(ValueError, "Digest mismatch"):
            prepare(self.frozen, self.case, "P01")

    def test_inert_text_and_reference_isolation(self):
        feed = read(FEED)
        text = "</script><script>fake</script>"
        feed["evidence"][1]["context"] = text
        feed["packets"][0]["claims"][0]["label"] = "Italian music"
        review = self.run_case(feed)
        html = (self.case / "review.html").read_text()
        self.assertNotIn(text, html)
        self.assertNotIn("Italian music", (self.case / "context.html").read_text())
        response = {
            "schema": "written-reference-v1",
            "participant_id": "P01",
            "timing": "before",
            "at": AT,
            "original": "private answer",
            "reflection": {
                "priorities": "",
                "history": "",
                "misleading": "",
                "missing": "",
                "connections": "",
            },
        }
        with connect(self.case) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM claim_topic WHERE route='alias'"
                ).fetchone()[0],
                1,
            )
            import_reference(db, response)
            import_reference(db, dict(response, at="2026-05-30T02:02:03Z"))
            self.assertEqual(evaluate(db)["participant_references"], 1)
            self.assertEqual(review, packet(db))
            self.assertNotIn("private answer", (self.case / "review.html").read_text())
            with self.assertRaises(ValueError):
                import_reference(db, dict(response, participant_id="P02"))
            with self.assertRaises(ValueError):
                grade_history(
                    db, self._json("other.json", {"prediction_sha256": "other"}), FEED
                )

    def _json(self, name, obj):
        path = self.base / name
        path.write_text(encode(obj), encoding="utf-8-sig")
        return path

    def test_post_freeze_grades(self):
        self.run_case()
        ref = {"self_report": [{"id": "S1", "detail": "test statement"}]}
        path = self.base / "ref.json"
        path.write_text(encode(ref))
        comparison = {
            "prediction_sha256": read(self.frozen / "freeze.json")["prediction_sha256"],
            "reference_sha256": digest(ref),
            "rows": [
                {
                    "ref_id": "S1",
                    "status": "Matched",
                    "claim_ids": ["C0001"],
                    "explanation": "booking",
                }
            ],
        }
        with connect(self.case) as db:
            grade_history(db, self._json("comparison.json", comparison), path)
            metrics = evaluate(db)
            self.assertEqual(metrics["historical_grades"], {"Matched": 1})
            self.assertEqual(metrics["written"]["10"]["reference_links"], 1)
            self.assertEqual(metrics["all"]["unjudged"], 3)

    def test_blind_original_survives_answers_and_duplicate_downloads(self):
        review = self.run_case()
        first = next(c for c in review["claims"] if c["id"] == "C0001")
        common = {"claim_id": first["id"], "at": AT, "surface": "list"}

        def event(key, action, display="1", **fields):
            return dict(
                common, event_id=key, action=action, exposure_id=display, **fields
            )

        rows = [
            event("1", "shown", label=first["label"], kind=first["kind"], position=2),
            event("2", "yes"),
            event("3", "pick"),
            event("4", "hide"),
        ]
        payload = {k: review[k] for k in ("run_id", "packet_id", "participant_id")}
        payload.update(schema="written-feedback-v1", events=rows)
        with connect(self.case) as db:
            self.assertEqual(
                import_review(db, read(self._json("export.json", payload))), 4
            )
            self.assertEqual(import_review(db, payload), 0)
            self.assertEqual(evaluate(db)["all"]["confirmed"], 1)
            self.assertEqual(evaluate(db)["all_priorities"], 1)
            self.assertEqual(len(profile(db)), 2)
            self.assertEqual(find(db, "linocut"), [])
            self.assertEqual(packet(db), review)
            for key in ("run_id", "packet_id", "participant_id"):
                with self.assertRaises(ValueError):
                    import_review(db, {**payload, key: "other"})
            rows.extend(
                [
                    event("5", "restore"),
                    event(
                        "6",
                        "shown",
                        "6",
                        position=2,
                        label=first["label"],
                        kind=first["kind"],
                    ),
                    event("7", "correct", "6", label="Printmaking", kind="interest"),
                ]
            )
            self.assertEqual(import_review(db, payload), 3)
            self.assertEqual(evaluate(db)["first_response"]["overall"]["confirmed"], 1)
            self.assertEqual(evaluate(db)["all"]["confirmed"], 0)
            self.assertEqual(evaluate(db)["all_priorities"], 0)
            self.assertNotIn("ids", profile(db)[0])
            self.assertEqual(profile(db)[0]["label"], "Printmaking")
            self.assertEqual(packet(db), review)
        refresh(self.case.parent)
        self.assertTrue((self.case.parent / "index.html").is_file())
        self.assertEqual(read(self.case / "benchmark.json")["edited_claims"], 1)
        self.assertNotIn("Printmaking", (self.case.parent / "index.html").read_text())

    def test_unsupported_cannot_become_a_connection(self):
        feed = read(FEED)
        for c in feed["evidence"][:3]:
            c["action"] = "Account status"
        review = self.run_case(feed)
        self.assertEqual(len(review["claims"]), 2)
        self.assertTrue(
            all(i["id"] not in ["E1", "E2", "E3"] for i in review["evidence"])
        )
        with connect(self.case) as db:
            self.assertEqual(evaluate(db)["held"], {"no eligible action": 1})

    def test_duplicate_owner_snapshot_cannot_stand_in_for_new_users(self):
        self.run_case()
        prepare(self.frozen, self.case.parent / "P02", "P02")
        with self.assertRaisesRegex(ValueError, "distinct snapshot"):
            refresh(self.case.parent)

    def test_sample_separates_priority_from_discovery(self):
        rows = [
            {
                "id": str(i),
                "confidence": "supported" if i < 20 else "tentative",
                "support_score": 100 - i,
                "rank": i + 1,
                "features": {
                    "independent_events": 1 if 10 <= i < 20 else 3,
                    "unknown_event_count": 0,
                },
            }
            for i in range(40)
        ]
        q = choose(rows, "seed")
        self.assertEqual(q, choose(rows, "seed"))
        self.assertEqual(len({x["id"] for x in q}), 20)
        self.assertEqual(
            [x["reason"] for x in q], ["top"] * 10 + ["single"] * 5 + ["uncertain"] * 5
        )
        self.assertEqual(
            [x["probability"] for x in q], [1] * 10 + [0.5] * 5 + [0.25] * 5
        )
