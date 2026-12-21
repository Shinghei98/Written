"""In-process fake responses only. Subprocess launches are forbidden in these tests."""

import json
from unittest import TestCase
from unittest.mock import patch

import personality_worker as worker
import run_sol_analysis as runner
import test_incremental_sol as incremental_fixtures
import test_run_sol_analysis as fixtures
from written_ontology import sol_recall as recall
from written_ontology.v1 import Store, extraction


class Integration(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("No external transport")))
        self.enterContext(patch.object(runner, "_codex", side_effect=AssertionError("No live calls")))

    def fixture(self, kind):
        case = kind()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def check_snapshot(self, run):
        screen = run / "screen"
        snapshot = recall.load(screen / "ontology-v1.json")
        verified = recall.load(screen/"candidates.json")
        trail = {k:dict(target=k) for k in verified}
        sources = set()
        permitted = {}
        for key, row in recall.load(screen / "citations.json").items():
            sources.add(row["source"])
            permitted[key] = dict({k: row.get(k) for k in ("id","source","action","date","event","context")},
                                  owner="synthetic-reader", synthetic=True)
        with Store(synthetic=True) as store:
            out = extraction.resolve_bundle(store, "synthetic-reader", snapshot,
                proof_sha256=recall.sha(run / "proof.json"), model=runner.MODEL,
                candidates=recall.load(screen / "candidates.json"), verified=verified, trail=trail,
                permitted_rows=permitted, allowed_sources=sources)
            self.assertTrue(out)
            self.assertEqual(out.keys(), verified.keys())
            self.assertTrue(all(row["resolution"] == "novel" for row in out.values()))
            self.assertFalse(store.review("synthetic-reader"))
        return snapshot

    def test_direct_vision_fusion_and_resume_reuse_ontology(self):
        guided = self.fixture(fixtures.Driver)
        guided.stage()
        with patch.object(runner, "_codex", side_effect=guided.model) as calls:
            new = guided.read()
        self.assertEqual(new,1)
        self.assertEqual(calls.call_count,3)
        self.assertTrue(any(call.args[2] for call in calls.call_args_list))
        self.assertEqual([set(call.args[1]["properties"]) for call in calls.call_args_list],
                         [{"observations"}, {"observations"}, {"findings"}])
        expected = self.check_snapshot(guided.run)
        self.assertEqual(guided.read(), new)
        self.assertEqual(self.check_snapshot(guided.run), expected)
        out = guided.base / "sealed"
        recall.seal(guided.run, out)
        sealed = recall.load(out / "predictions.json")
        self.assertEqual({row["ontology"]["term"] for row in sealed["claims"]},{"making ceramics"})
        freeze = recall.load(out / "freeze.json")
        name = "screen/ontology-v1.json"
        self.assertEqual(freeze["responses"][name], recall.sha(out / "responses" / name))
        self.assertEqual(recall.load(out / "responses" / name), expected)
        self.assertEqual(recall.load(guided.run / "screen/verified.json")["files"]["ontology-v1.json"],
                         freeze["responses"][name])
        # Even a plausible hint cannot be swapped into the verified review.
        path = guided.run / name
        expected["panels"][0]["model"] = "different-reader"
        path.chmod(0o600)
        path.write_text(json.dumps(expected))
        with self.assertRaisesRegex(ValueError, "changed card verification"):
            recall.seal(guided.run, guided.base / "tampered")

    def test_direct_evidence_digest_rejects_changed_proposal_or_citation(self):
        sample = self.fixture(fixtures.Driver)
        sample.stage(False)
        with patch.object(runner, "_codex", side_effect=sample.model):
            sample.read()
        snapshot = self.check_snapshot(sample.run)
        screen = sample.run/"screen"
        candidates = recall.load(screen/"candidates.json")
        index = recall.load(screen/"citations.json")
        before = dict(model=runner.MODEL, proof_sha256=recall.sha(sample.run/"proof.json"),
                      candidates=candidates, verified=candidates, permitted_rows=index,
                      trail={k:dict(target=k) for k in candidates})
        extraction.replay_bundle(snapshot, **before)
        with self.assertRaises(ValueError):
            extraction.replay_bundle(snapshot, **dict(before,permitted_rows={}))
        with self.assertRaises(ValueError):
            extraction.replay_bundle(snapshot, **dict(before,proof_sha256="b"*64))
        first = next(iter(candidates))
        candidates[first]["ids"] = ["outside"]
        with self.assertRaises(ValueError):
            extraction.replay_bundle(snapshot, **before)

    def test_complete_snapshot_is_the_only_route_to_a_card(self):
        import phone_trial_gate
        f = self.fixture(incremental_fixtures.Lifecycle)
        f.stage([incremental_fixtures.CLAY, incremental_fixtures.REPORT])
        f.read()
        report = f.seal()
        raw = runner._json(report).encode()
        cards, _ = worker.card_delivery.sealed(raw, runner.sha256(raw).hexdigest(),
            f.base/"delivery", lambda:None, (), owner=fixtures.OWNER)
        card, = cards
        proof = card["_trace"]
        self.assertEqual(proof["stage"], "sealed")
        self.assertNotIn("additional_reviews", proof)
        self.assertEqual(proof["request_sha256"], report["investigation"]["request"])
        self.assertEqual(proof["response_sha256"], report["investigation"]["response"])
        phone_trial_gate.validate_review(proof, phone_trial_gate.fresh_reviews(f.session))
