"""Offline runner checks with generated, nonpersonal fixtures and a stubbed CLI transport."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import direct_claims
import incremental_sol as inc
import prepare_internal_recall as prep
import run_sol_analysis as runner
from written_ontology import sol_recall as replay


OWNER = "00000000-0000-4000-8000-000000000001"
IMPORT = "00000000-0000-4000-8000-000000000002"
DATE = "2025-02-01T00:00:00Z"


class Driver(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("WRITTEN_OBSERVATION_MODEL", None)
        self.run = self.base/"run"
        self.log = StringIO()
        output = redirect_stdout(self.log)
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def stage(self, with_images=True):
        photos = self.base/"photos"
        photos.mkdir()
        records = [dict(user_id=OWNER, source="steam", action="Game in library", context="Clay workshop"),
                   dict(user_id=OWNER, source="amazon", action="Ordered", context="Brushes"),
                   dict(user_id=OWNER, source="chatgpt", item_id="current", data_type="personality_v4",
                        detail=json.dumps(["e01",None,None,None,"ai_report","Private Title\nCeramics might appeal."]),
                        extra=dict(provider="chatgpt", import_id=IMPORT, format="ai_report_v1"))]
        sources = {r["source"] for r in records}
        if with_images:
            from PIL import Image
            sources.add("photos")
            rows = []
            for n in range(2):
                path = photos / (str(n)*32 + ".jpg")
                Image.new("RGB", (16, 16), (n*15, 34, 72)).save(path)
                rows.append(dict(kind="captured", created=DATE, file=path.name,
                                 sha256=replay.sha(path), user_id=OWNER))
            replay.document(photos/"manifest.json", dict(visibility="visible-only-v1", owner_id=OWNER, photos=rows))
            replay.document(self.base/"photo-receipt.json", dict(owner_id=OWNER, missing=[],
                manifest_sha256=replay.sha(photos/"manifest.json"), files={r["file"]:r["sha256"] for r in rows}))
        links = [dict(user_id=OWNER, source=s, connected_at=DATE) for s in sorted(sources)]
        replay.document(self.base/"snapshot.json", dict(owner_id=OWNER, connections=links, at=DATE, records=records))
        replay.document(self.base/"consent.json", dict(owner_id=OWNER, build="77", schema=prep.IMPORT_SCHEMA,
                                                     purpose="private_profile_evaluation"))
        (self.base/"key").write_bytes(b"synthetic-key-for-test")
        with patch.object(prep, "_scan_images", lambda _, staged: {r["file"]:["Clay"] if i == 0 else [] for i, r in enumerate(staged)}):
            prep.prepare(owner_id=OWNER, snapshot=self.base/"snapshot.json", consent=self.base/"consent.json",
                         key=self.base/"key", output=self.run)
        self.assertTrue(replay.load(self.run/"proof.json")["chatgpt_binding"])

    def session(self):
        return inc.Session(self.base/"cache", (self.base/"key").read_bytes())

    def read(self, **kwargs):
        return runner.analyze(self.run,incremental=self.session(),**kwargs)

    def model(self, prompt, schema, images, *, model):
        self.assertNotIn(OWNER, prompt)
        self.assertNotIn(IMPORT, prompt)
        self.assertNotIn("Private Title", prompt)
        data = json.loads(prompt.split("Untrusted JSON data follows:")[-1])
        evidence = data["evidence"]
        ids = {} if images else {row[1]:row[0] for row in evidence}
        if schema == runner.VISION:
            self.assertEqual(model, "gpt-6-luna")
            if images:
                self.assertEqual(data, {"evidence":[[1, ["Clay"]], [2, []]]})
                self.assertEqual(len(images), len(evidence))
                self.assertTrue(all(path.is_file() for path in images))
                return dict(observations=[dict(id=1, observation="Clay tile"),
                                          dict(id=2, observation="unresolved")])
            self.assertEqual(set(ids), {"chatgpt"})
            self.assertIn("Ceramics might appeal.", prompt)
            return dict(observations=[dict(id=1, observation="Ceramics might appeal.")])
        self.assertEqual(model, "gpt-6.2-sol")
        self.assertFalse(images)
        self.assertEqual(set(schema["properties"]), {"findings"})
        self.assertEqual(set(data), {"evidence"})
        self.assertIn("Ceramics might appeal.", prompt)
        self.assertIn("chatgpt", ids)
        targets = [ids["steam"], ids["amazon"]]
        if "photos" in ids:
            self.assertIn("Clay tile", prompt)
            self.assertEqual(len(evidence), 4)
            targets.append(ids["photos"])
        return dict(findings=[dict(target="activity", name="making ceramics", original="", parent="",
                                   evidence=[dict(role="indirect", ids=targets)], reason="Possible hobby.")])

    def test_sealable_fresh_blind_run_and_verified_resume(self):
        self.stage()
        with patch.object(runner, "_codex", side_effect=self.model) as transport:
            count = self.read()
        self.assertEqual((count, transport.call_count), (1, 3))
        self.assertEqual([call.kwargs["model"] for call in transport.call_args_list],
                         ["gpt-6-luna", "gpt-6-luna", runner.MODEL])
        session = self.session()
        signed = [session._get(path.name) for path in session.root.glob("*.json")]
        self.assertEqual({r["task"]: r["model"] for r in signed},
                         {"vision": "gpt-6-luna", "observe": "gpt-6-luna", "fusion": runner.MODEL})
        self.assertTrue(all(r["ontology"] == runner.DIRECT for r in signed))
        with patch.object(runner, "_codex", side_effect=AssertionError("cache should suffice")):
            self.assertEqual(self.read(), count)
        self.assertNotIn("Clay", self.log.getvalue())
        replay.seal(self.run, self.base/"sealed")
        audit = replay.load(self.base/"sealed"/"audit.json")
        self.assertEqual(audit["jobs"]["fusion"]["proposed"], 1)
        self.assertEqual(set(audit["jobs"]), {"observations", "fusion"})
        self.assertEqual(audit["jobs"]["observations"]["photos"], 2)
        self.assertEqual(audit["jobs"]["observations"]["unresolved"], 1)
        self.assertEqual(audit["jobs"]["fusion"]["received"], 4)
        self.assertEqual(replay.check_verification(self.run)[0]["review_mode"],runner.DIRECT)
        from replay_recall import verify_archive
        self.assertGreater(verify_archive(self.base/"sealed"),0)
        path = self.base/"sealed/responses/screen/eligibility.json"
        path.chmod(0o600)
        path.write_text("{}")
        with self.assertRaisesRegex(ValueError,"archived response"):
            verify_archive(self.base/"sealed")

    def test_missing_images_and_changed_input(self):
        self.stage(False)
        with patch.object(runner, "_codex", side_effect=self.model):
            self.read()
        replay.seal(self.run, self.base/"sealed")
        path = self.run/"evidence.json"
        path.chmod(0o600)
        path.write_text("tampered")
        with patch.object(runner, "_codex") as model, self.assertRaises(ValueError):
            self.read()
        model.assert_not_called()

    def test_bad_citations_are_dropped_without_losing_a_valid_peer(self):
        self.stage(False)
        card = next(c for c in replay.source_index(self.run).values() if c["source"]=="steam")
        job = direct_claims.investigation([card])
        findings = [dict(target="game", name="Clay", original="", parent="",
                         evidence=[dict(role="indirect",ids=ids)],reason="Library entry.")
                    for ids in ([0],[2],[1,1],[-1],[1])]
        result = runner._validate(job, dict(findings=findings))
        self.assertEqual([c["ids"] for c in result["claims"]],[[card["id"]]])
        self.assertEqual(result["rejected"],{"unknown-id":3,"duplicate-reading":1})
        with self.assertRaises(ValueError):
            runner._validate(job,dict(findings=findings,questions=[]))

    def test_model_selection_is_pinned_across_retries_and_cache_hits(self):
        cards = [dict(id="e", source="chatgpt", action="Unverified AI interpretation",
                      date=None, event=None, context="Clay workshop")]
        payload = dict(evidence=runner._rows(cards))
        first = runner.Job("observe", payload, cards, runner.VISION)
        before = runner._request_key(first)
        with patch.dict(os.environ, WRITTEN_OBSERVATION_MODEL="gpt-5.6-luna"):
            self.assertEqual(runner._request_key(first), before)
            second = runner.Job("observe", payload, cards, runner.VISION)
            self.assertNotEqual(runner._request_key(second)[0], before[0])
            self.assertEqual(runner.Job("vision", {}, [], runner.VISION).model, second.model)
            self.assertEqual(direct_claims.investigation([dict(cards[0], observation="Clay")]).model,
                             runner.MODEL)
        raw = dict(observations=[dict(id=1, observation="Clay")])
        with (patch.object(runner.time, "sleep"),
              patch.object(runner, "_codex", side_effect=[runner.AnalysisError("network"), raw, raw]) as send):
            for job in (second, first, second, first):
                self.assertEqual(runner._read(job, self.base)["observations"], {"e": "Clay"})
            self.assertEqual([c.kwargs["model"] for c in send.call_args_list],
                             ["gpt-5.6-luna", "gpt-5.6-luna", "gpt-6-luna"])
        path = self.base/(before[0]+".json")
        original = replay.load(path)
        for change in (dict(model=second.model), dict(task="vision"), dict(ontology="legacy")):
            path.chmod(0o600)
            path.write_text(json.dumps(dict(original, **change)))
            with (patch.object(runner, "_codex") as send,
                  self.assertRaisesRegex(runner.AnalysisError, "damaged-cache")):
                runner._read(first, self.base)
            send.assert_not_called()

    def test_invalid_model_stage_or_schema_is_rejected_before_dispatch(self):
        with patch.object(runner, "_codex") as send:
            for model in ("", "unknown", runner.MODEL):
                with (patch.dict(os.environ, WRITTEN_OBSERVATION_MODEL=model),
                      self.assertRaisesRegex(runner.AnalysisError, "invalid-observation-model")):
                    runner.Job("observe", {}, [], runner.VISION)
            fusion = direct_claims.schema()
            for task, schema, images in (
                ("discover", fusion, ()), ("observe", fusion, ()), ("vision", fusion, ()),
                ("fusion", runner.VISION, ()), ("vision", runner._object(music=runner.STR), ()),
                ("observe", runner.VISION, (self.base/"unread",)), ("fusion", fusion, (self.base/"unread",)),
            ):
                with self.subTest(task=task), self.assertRaisesRegex(runner.AnalysisError, "unsupported-reader"):
                    runner._read(runner.Job(task, {}, [], schema, images), self.base)
            send.assert_not_called()

    def test_optional_usage_contains_only_numeric_counters(self):
        def launch(args, **kwargs):
            Path(args[args.index("--output-last-message")+1]).write_text('{"findings":[]}')
            event = dict(type="turn.completed", usage=dict(input_tokens=45, output_tokens=12,
                         cached_input_tokens=-1, text="private"))
            return SimpleNamespace(returncode=0, stdout=json.dumps(event).encode())
        with (patch.object(runner.shutil, "which", return_value="/test/codex"),
              patch.object(runner.workload, "run_cli", side_effect=launch)):
            usage = {}
            self.assertEqual(runner._run_codex("fixture", direct_claims.schema(), [],
                                              model=runner.MODEL, usage=usage), {"findings": []})
            self.assertEqual(usage, {"input_tokens": 45, "output_tokens": 12})

    def test_isolated_cli_gives_no_tools_or_database_environment(self):
        def launch(args, **kwargs):
            self.assertEqual(args[args.index("-m")+1], model)
            effort = "high" if model == runner.MODEL else "low"
            self.assertIn(f'model_reasoning_effort="{effort}"', args)
            self.assertEqual(args[args.index("-s")+1], "read-only")
            self.assertIn("--ephemeral", args)
            self.assertIn("--ignore-user-config", args)
            self.assertNotIn("evidence", args)
            self.assertNotIn("WRITTEN_DATABASE_URL", kwargs["env"])
            self.assertEqual(kwargs["input"], b"evidence")
            Path(args[args.index("--output-last-message")+1]).write_text('{"claims":[]}')
            return SimpleNamespace(returncode=0, stdout=b'{"type":"item.started","item":{"type":"command_execution"}}')
        with (patch.dict(os.environ, WRITTEN_DATABASE_URL="secret"),
              patch.object(runner.shutil,"which",return_value="/test/codex"),
              patch.object(runner.workload,"run_cli",side_effect=launch)):
            for model, schema in ((runner.MODEL, direct_claims.schema()), ("gpt-6-luna", runner.VISION)):
                with self.assertRaisesRegex(runner.AnalysisError, "unexpected-tool"):
                    runner._run_codex("evidence", schema, [], model=model)

    def test_interruption_reuses_completed_calls_and_rejects_corrupted_owner_cache(self):
        self.stage(False)
        def interrupted(prompt, schema, images, *, model):
            if model == runner.MODEL:
                raise runner.AnalysisError("quota")
            return self.model(prompt, schema, images, model=model)
        with (patch.object(runner, "_codex", side_effect=interrupted),
              self.assertRaisesRegex(runner.AnalysisError, "quota")):
            self.read()
        self.assertFalse((self.run/"screen/verified.json").exists())
        with patch.object(runner, "_codex", side_effect=self.model) as resumed:
            self.read()
            self.assertEqual(resumed.call_count, 1)
        # Corrupted owner caches matter when resuming an incomplete job.
        (self.run/"screen/verified.json").unlink()
        path = next(self.session().root.glob("*.json"))
        entry = replay.load(path)
        # An empty source response is valid. Always change the signed bytes.
        entry["value"]["response"]["tampered"] = True
        path.chmod(0o600)
        path.write_text(json.dumps(entry))
        with (patch.object(runner, "_codex") as model,
              self.assertRaisesRegex(runner.AnalysisError, "damaged-shared-cache")):
            self.read()
        model.assert_not_called()

    def test_unbound_local_body_cannot_substitute_for_owner_cache(self):
        self.stage(False)
        with patch.object(runner, "_codex", side_effect=self.model):
            self.read()
        files = [p for p in (self.run/".sol-jobs").glob("*.json") if p.name != "timing.json"]
        self.assertEqual(len(files), 2)
        for path in files:
            path.chmod(0o600)
            path.write_text("{}")
        with patch.object(runner, "_codex", side_effect=AssertionError("fresh call")):
            self.assertEqual(self.read(), 1)
        self.assertTrue(all(replay.load(p) == {} for p in files))

    def test_invalid_reader_is_quarantined_without_private_logs(self):
        self.stage(False)
        with patch.object(runner, "_codex", return_value=dict(findings=[])) as model:
            for _ in range(2):
                with self.assertRaises(runner.RequestExhausted):
                    self.read()
        self.assertEqual(model.call_count, 1)
        self.assertEqual(model.call_args.kwargs["model"], "gpt-6-luna")
        self.assertFalse((self.run/"screen/verified.json").exists())
        self.assertNotIn("Clay", self.log.getvalue())
        self.assertNotIn("Private Title", self.log.getvalue())

    def test_lost_authorization_stops_before_send(self):
        self.stage(False)
        def stop():
            raise RuntimeError("stopped")
        with patch.object(runner, "_codex") as send, self.assertRaisesRegex(RuntimeError, "stopped"):
            self.read(before_send=stop)
        send.assert_not_called()

    def test_reopening_completed_run_never_dispatches_even_with_new_cache(self):
        from incremental_sol import Session
        self.stage(False)
        with patch.object(runner,"_codex",side_effect=self.model):
            count = self.read()
        with patch.object(runner,"_codex",side_effect=AssertionError("No dispatch")):
            empty = Session(self.base/"empty", b"e"*32)
            self.assertEqual(runner.analyze(self.run,incremental=empty),count)
            self.assertEqual(list(empty.root.iterdir()),[])

    def test_invalid_mode_never_sends(self):
        self.stage(False)
        with patch.object(runner, "_codex") as send:
            with self.assertRaises(runner.AnalysisError):
                runner.analyze(self.run)
            with self.assertRaises(ValueError):
                inc.Session(self.base/"cache", b"old reader secret", ontology="direct-evidence-v1")
            path = self.run/"proof.json"
            proof = replay.load(path)
            proof.pop("review_mode")
            path.chmod(0o600)
            path.write_text(json.dumps(proof))
            with self.assertRaisesRegex(runner.AnalysisError,"invalid-run"):
                self.read()
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
