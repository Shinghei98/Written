"""Synthetic import-to-profile tests. The transport cannot reach an external model."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import direct_claims
import incremental_sol
import prepare_internal_recall as prep
from publish_personality_result import verified_receipt
import run_sol_analysis as sol
import sol_workload as trace
from test_run_sol_analysis import OWNER, IMPORT, DATE
from written_ontology import sol_recall as replay


def row(source, action, subject, day="2025-01-12", event=None):
    return dict(user_id=OWNER,source=source,action=action,context=subject,date=day,event=event)


CLAY = row("steam","Game in library","Clay studio")
GLAZE = row("amazon","Ordered","Glaze brush")
REPORT = dict(user_id=OWNER,source="chatgpt",item_id="current",data_type="personality_v4",
              detail=json.dumps(["e01",None,None,None,"ai_report","Report\nA speculative interpretation."]),
              extra=dict(provider="chatgpt",import_id=IMPORT,format="ai_report_v1"))


class Lifecycle(TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.base = Path(scratch)
        self.log = self.enterContext(redirect_stdout(StringIO()))
        self.key = self.base/"key"
        self.key.write_bytes(b"synthetic-key-for-test")
        self.calls = []
        self.number = 0
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(sol, "_codex", side_effect=self.model))
        self.enterContext(patch.object(prep, "_scan_images",
                                    side_effect=lambda _,rows:{r["file"]:["Clay"] for r in rows}))

    def model(self, prompt, schema, images, *, model):
        self.assertNotIn("Item unavailable",prompt)
        data = json.loads(prompt.split("Untrusted JSON data follows:")[-1])
        rows = data["evidence"]
        if schema == sol.VISION:
            self.assertIn(model, replay.OBSERVATION_MODELS)
            self.assertTrue(images)
            self.calls.append(("vision", rows, len(images)))
            self.assertEqual(len(images), len(rows))
            self.assertTrue(all(path.is_file() for path in images))
            return dict(observations=[dict(id=r[0], observation="Clay vase") for r in rows])
        self.assertEqual(model, sol.MODEL)
        self.assertFalse(images)
        self.assertEqual(set(schema["properties"]), {"findings"})
        self.assertEqual(set(data), {"evidence", "by_field"})
        self.calls.append(("fusion", rows, 0))
        ids = [r[0] for r in rows if r[1] in {"steam", "amazon", "photos"}]
        return dict(findings=[dict(target="activity", name="making ceramics", original="", parent="",
                                   evidence=[dict(role="indirect", ids=ids)],
                                   reason="The material may be incidental.")]
                    if ids else [])

    def stage(self,records,*,frames=()):
        self.number += 1
        self.calls.clear()
        self.run = self.base/str(self.number)
        sources = {r["source"] for r in records}
        args = {}
        if frames:
            from PIL import Image
            sources.add("photos")
            path = self.base/f"photos-{self.number}"
            path.mkdir()
            inventory = []
            for i,(color,day,*details) in enumerate(frames):
                f = path/(f"{i:032x}.jpg")
                Image.new("RGB",(8,8),color).save(f)
                inventory.append(dict(file=f.name,kind="captured",created=day,sha256=replay.sha(f)))
                if details:
                    inventory[-1].update(*details)
            replay.document(path/"manifest.json",dict(visibility="visible-only-v1", photos=inventory,owner_id=OWNER))
            replay.document(path/"receipt",dict(owner_id=OWNER,missing=[],
                files={r["file"]:r["sha256"] for r in inventory},
                manifest_sha256=replay.sha(path/"manifest.json")))
            args.update(photos=path,photo_receipt=path/"receipt")
        snap = self.base/f"source-{self.number}"
        consent = self.base/f"grant-{self.number}"
        replay.document(snap,dict(owner_id=OWNER,at=DATE,records=records,
                        connections=[dict(user_id=OWNER,source=s,connected_at=DATE) for s in sorted(sources)]))
        replay.document(consent,dict(owner_id=OWNER,build="77",schema=prep.IMPORT_SCHEMA,
                        purpose="private_profile_evaluation"))
        return prep.prepare(owner_id=OWNER,snapshot=snap,consent=consent,key=self.key,output=self.run,
                            **args)

    def read(self, *, secret=None, before=None):
        self.session = incremental_sol.Session(self.base/"cache",secret or self.key.read_bytes())
        return sol.analyze(self.run,before_send=before,incremental=self.session)

    def seal(self):
        out = self.run.parent/("sealed-"+self.run.name)
        verified_receipt(run=self.run,output=out,owner_id=UUID(OWNER),key=self.key)
        return replay.load(out/"predictions.json")

    def test_no_requests_before_personality_then_one_global_review(self):
        self.stage([CLAY, GLAZE])
        with self.assertRaisesRegex(sol.AnalysisError, "complete-personality-import-required"):
            self.read()
        self.assertFalse(self.calls)
        self.assertFalse((self.run / "screen").exists())
        self.stage([REPORT,GLAZE,CLAY])
        self.assertEqual(self.read(),1)
        self.assertEqual([c[0] for c in self.calls], ["fusion"])
        self.assertEqual({r[1] for r in self.calls[-1][1]}, {"steam", "amazon", "chatgpt"})
        sent, = [r for r in self.calls[0][1] if r[1] == "chatgpt"]
        self.assertEqual(sent[2:], ["Unverified AI interpretation", None, "A speculative interpretation.", None])
        report = self.seal()
        report_card, = [c for c in report["evidence"] if c["source"] == "chatgpt"]
        self.assertNotIn("extraction", report_card)
        self.assertEqual(replay.load(self.run/"fusion"/"observations.json"), {})
        self.assertNotIn("summary",report)
        self.assertFalse((self.run/"editor").exists())
        self.assertEqual(report["questions"], [])
        self.assertEqual(report["review_mode"], sol.DIRECT)
        self.assertEqual(set(report["eligibility"]), {"fusion-001"})
        import live_card_policy
        question, = live_card_policy.select(report)["questions"]
        self.assertEqual(len(question["claim_ids"]),1)
        claims = report["claims"]
        self.assertEqual(claims[0]["source_count"], 2)
        self.assertEqual(claims[0]["confidence"], "tentative")
        self.stage([REPORT,GLAZE,CLAY])
        self.assertEqual(self.read(before=lambda:self.fail("unchanged inputs require no requests")),1)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.seal()["claims"],claims)

    def test_failed_photo_packet_retries_alone_then_seals_with_explicit_gap(self):
        self.stage([CLAY, REPORT], frames=[((n * 9, 100, 180), DATE) for n in range(26)])
        sizes = []
        def reader(prompt, schema, images, *, model):
            if images:
                sizes.append(len(images))
                if len(images) == 1:
                    return {"observations": []}
            return self.model(prompt, schema, images, model=model)
        with patch.object(sol, "_codex", side_effect=reader):
            self.read()
            self.assertCountEqual(sizes, [1, 1, 25])
            notes = replay.load(self.run/"fusion"/"observations.json")
            gaps = [n for n in notes.values() if "failures" in n]
            self.assertEqual(len(gaps), 1)
            self.assertEqual(gaps[0]["failures"], ["missing observation ids 1"] * 2)
            self.assertNotIn("response", gaps[0])
            self.assertEqual(len(self.seal()["claims"]), 1)
            self.read(before=lambda: self.fail("restarted worker resent a finished packet"))
        self.assertCountEqual(sizes, [1, 1, 25])

    def test_question_change_after_review_is_rejected(self):
        self.stage([CLAY,REPORT])
        self.read()
        path=self.run/"screen"/"questions.json"
        self.assertFalse(path.exists())
        path.write_text('{"unexpected":true}')
        with self.assertRaisesRegex(ValueError,"legacy edits or questions"):
            self.seal()

    def test_trace_joins_preparation_reused_reads_and_sealed_cross_source_card(self):
        import card_delivery
        from trial_report import coverage
        from types import SimpleNamespace
        self.enterContext(patch.object(trace, "ENABLED", True))
        project = SimpleNamespace(cache_root=self.base/"cache")
        project.cache_root.mkdir(mode=0o700)
        self.stage([CLAY, GLAZE, REPORT])
        self.read()
        report = self.seal()
        with trace.selection(project, "sealed"):
            card_delivery._review(report, self.base/"audit", lambda: None, owner="fixture")
        events = (project.cache_root/"sol-workload.jsonl").read_text().splitlines()
        result = coverage(list(map(json.loads, events)))
        self.assertTrue(result["final_inventory"])
        panels = {trace._tag(e["panel"]) for e in report["eligibility"].values()}
        self.assertEqual(set(result["trail"]["claims"]), panels)
        self.assertEqual(set(result["trail"]["routes"]), panels)
        self.assertEqual((result["observations"],result["claim_count"]), (3,1))
        self.assertEqual((result["missing_links"],result["uncaptured"]), (0,0))
        self.assertEqual((result["cross_source_pools"],result["selected"]), (1,1))
        self.assertEqual(result["sources"]["chatgpt"]["investigation"], {"uncited":1})
        self.assertEqual(result["sources"]["chatgpt"]["extraction"], {"literal":1})
        for source in ("steam","amazon"):
            self.assertEqual(result["sources"][source]["extraction"], {"literal":1})
            self.assertEqual(result["sources"][source]["investigation"], {"cited":1})
            self.assertEqual(result["sources"][source]["cards"], 1)

    def test_new_action_new_day_and_removed_evidence(self):
        self.stage([CLAY,GLAZE,REPORT])
        self.read()
        new = dict(CLAY,action="Played",date="2025-01-19")
        self.stage([CLAY,new,REPORT,GLAZE])
        self.read()
        self.assertEqual([kind for kind, _, _ in self.calls], ["fusion"])
        self.assertCountEqual([r[2] for r in self.calls[0][1] if r[1]=="steam"],
                              [CLAY["action"], "Played"])
        self.stage([CLAY,new,REPORT])
        self.read()
        self.assertEqual([kind for kind, _, _ in self.calls], ["fusion"])
        result = self.seal()
        self.assertFalse(any("amazon" in c["sources"] for c in result["claims"]))
        self.assertEqual(len([c for c in result["evidence"] if c["source"]=="steam"]),2)
        self.stage([CLAY,new,REPORT])
        self.read(secret=b"different-participant-secret")
        self.assertEqual([c[0] for c in self.calls], ["fusion"])

    def test_changed_snapshot_rebuilds_full_visual_packet_and_deduplicates(self):
        self.stage([REPORT],frames=[("blue",DATE),("blue",DATE)])
        self.read()
        self.assertEqual(sum(n for _,_,n in self.calls),1)
        kind, rows, images = self.calls[-1]
        self.assertEqual((kind, images), ("fusion", 0))
        context, = [r[4] for r in rows if r[1]=="photos"]
        self.assertEqual(context["observation"], "Clay vase")
        self.assertEqual(context["ocr"], ["Clay"])
        self.assertNotIn("image", context)
        self.assertIn("metadata", context)
        earlier = "2025-01-01T00:00:00Z"
        proof = self.stage([REPORT,CLAY],frames=[("red",earlier),("blue",DATE),("blue",DATE)])
        self.read()
        self.assertEqual(proof["screening"]["aliases"],{"P0003":"P0002"})
        self.assertEqual(sum(n for _,_,n in self.calls),2)
        self.stage([REPORT,CLAY],frames=[("red",earlier),("blue",DATE),("blue",DATE)])
        self.read()
        self.assertFalse(self.calls)
        self.assertEqual(self.session.stats["vision"]["shared"],1)
        sealed = self.seal()
        ids = {i for c in sealed["claims"] for i in c["ids"] if i.startswith("P")}
        self.assertEqual(ids,{"P0001","P0002"})
        self.assertEqual(len([r for r in sealed["evidence"] if r.get("photo")]),2)

    def test_shared_visual_extraction_preserves_each_occurrence(self):
        from trial_report import coverage
        self.enterContext(patch.object(trace, "ENABLED", True))
        (self.base/"cache").mkdir(mode=0o700)
        earlier = "2025-01-01T08:30:00Z"
        proof = self.stage([REPORT], frames=[
            ("blue", earlier, dict(city="Old Port", event="one")),
            ("blue", DATE, dict(kind="saved", city="North Point", event="two")),
        ])
        self.assertFalse(proof["screening"]["aliases"])
        self.assertEqual(self.read(), 1)
        self.assertEqual([rows for kind, rows, _ in self.calls if kind == "vision"], [[[1, ["Clay"]]]])
        photos = [r for r in self.calls[-1][1] if r[1] == "photos"]
        self.assertEqual([(r[2], r[3], r[4]["metadata"]["city"]) for r in photos], [
            ("Camera capture", earlier[:10], "Old Port"), ("Saved image", DATE[:10], "North Point")])
        self.assertEqual([r[4]["observation"] for r in photos], ["Clay vase", "Clay vase"])
        self.assertEqual([r[5] for r in photos], [1, 2])
        sealed = self.seal()
        first, second = [c for c in sealed["evidence"] if c.get("photo")]
        self.assertEqual(first["extraction"], second["extraction"])
        self.assertNotEqual(first["event"], second["event"])
        self.assertNotEqual(first["stable_id"], second["stable_id"])
        events = (self.base/"cache"/"sol-workload.jsonl").read_text().splitlines()
        result = coverage(list(map(json.loads, events)))
        self.assertEqual(result["sources"]["photos"]["extraction"], {"observed": 2})
        self.assertEqual(result["sources"]["photos"]["investigation"], {"cited": 2})
        self.assertEqual(result["uncaptured"], 0)

    def test_completely_uninformative_source_makes_no_calls(self):
        self.stage([CLAY,REPORT,row("apple_music","Rating","Item unavailable",None)])
        self.assertEqual(self.read(),1)
        self.assertTrue(all(r["source"]!="apple_music" for r in self.seal()["evidence"]))

    def test_mirrors_subjectless_actions_and_exact_duplicates(self):
        self.enterContext(patch.object(trace, "ENABLED", True))
        (self.base/"cache").mkdir(mode=0o700)
        skip = row("apple_music","Rating","Item unavailable",None)
        track = "Study · Trio · album=Red"
        cloud = row("apple_music","Library track",track+" · genres=Jazz",None,"same")
        library = row("music_library","Library track",track+" · plays=4",DATE,"same")
        proof = self.stage([cloud,library,CLAY,CLAY,skip,REPORT])
        self.assertEqual(proof["projected_duplicate_count"],1)
        self.assertEqual(len(proof["screening"]["skipped"]),1)
        self.assertEqual(len(proof["screening"]["mirrors"]),1)
        self.read()
        self.assertFalse(any(r[1]=="apple_music" for _,rows,_ in self.calls for r in rows))
        card, = [c for c in self.seal()["evidence"] if c["source"]=="music_library"]
        self.assertIn("plays=4",card["context"])
        self.assertIn("genres=Jazz",card["context"])
        self.assertEqual(card["mirror"]["source"],"apple_music")
        rows = (self.base/"cache"/"sol-workload.jsonl").read_text().splitlines()
        inventory, = [event for event in map(json.loads, rows) if event["step"] == "inventory"]
        self.assertNotIn("prewarm", inventory)
        self.assertEqual(inventory["projected_duplicate_count"], 1)
        self.assertEqual(inventory["screened"]["apple_music"], dict(mirrors=1, skipped=1, aliases=0))
        self.assertEqual(inventory["prepared"]["music_library"], [incremental_sol.observation_tag(card)])
        for source, total in inventory["cards_by_source"].items():
            self.assertEqual(total, sum(inventory["screened"][source].values())
                             + len(inventory["prepared"][source]))

    def test_changed_screen_or_cache_and_failed_guard(self):
        self.stage([CLAY,REPORT])
        self.read()
        for file in self.session.root.glob("*.json"):
            file.chmod(0o600)
            value = replay.load(file)
            value["mac"]="0"*64
            file.write_text(json.dumps(value))
        self.stage([CLAY,REPORT])
        with self.assertRaisesRegex(sol.AnalysisError,"damaged-shared-cache"):
            self.read()
        proof = self.stage([CLAY,REPORT])
        path = self.run/"proof.json"
        path.chmod(0o600)
        proof["screening"]["retained"]=0
        path.write_text(json.dumps(proof))
        with self.assertRaisesRegex(ValueError,"Changed evidence screening"):
            self.read()
        self.assertFalse(self.calls)

    def test_only_global_investigation_issues_claims(self):
        self.stage([CLAY, GLAZE, REPORT])
        self.assertEqual(self.read(), 1)
        seal = self.seal()
        self.assertEqual(set(seal["eligibility"]), {"fusion-001"})
        metrics = replay.load(self.run/".sol-jobs"/"timing.json")
        self.assertEqual(metrics["investigation"], dict(received=3, unresolved=0, findings=1))
        self.assertEqual(set(metrics["jobs"]), {"fusion"})
        self.assertEqual(len(seal["claims"][0]["ids"]), 2)
        self.assertEqual(len(seal["evidence"]), 3)

    def test_empty_global_answer_is_a_valid_empty_review(self):
        self.stage([CLAY, REPORT])
        def investigate(prompt, schema, images, *, model):
            if "findings" in schema["properties"]:
                return dict(findings=[])
            return self.model(prompt, schema, images, model=model)
        with patch.object(sol, "_codex", side_effect=investigate):
            self.assertEqual(self.read(), 0)
        self.assertEqual(self.seal()["claims"], [])

    def test_invalid_global_receipt_and_legacy_inputs_fail_closed(self):
        self.stage([CLAY,REPORT])
        def reject(prompt, schema, images, *, model):
            if "findings" in schema["properties"]:
                return dict(findings=[], keep=[])
            return self.model(prompt, schema, images, model=model)
        with patch.object(sol, "_codex", side_effect=reject), self.assertRaises(sol.RequestExhausted):
            self.read()
        self.assertFalse((self.run/"screen"/"verified.json").exists())
        for variant in (dict(prewarm=True), dict(review_mode="global-investigation-v1"),
                        dict(review_mode="direct-evidence-v3"), dict(image_review={"missing":1})):
            proof = self.stage([CLAY,REPORT])
            path = self.run/"proof.json"
            path.chmod(0o600)
            path.write_text(json.dumps(dict(proof, **variant)))
            with self.assertRaises(sol.AnalysisError):
                self.read()
            self.assertEqual(self.calls, [])

    def test_preparation_gate_blocks_further_sends(self):
        self.stage([CLAY,REPORT])
        with self.assertRaisesRegex(RuntimeError,"expired"):
            self.read(secret=b"a-different-secret",before=lambda: (_ for _ in ()).throw(RuntimeError("expired")))
        self.assertFalse(self.calls)


class ReaderCoverage(TestCase):
    def setUp(self):
        self.enterContext(patch.object(trace, "ENABLED", True))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Offline only")))
        self.enterContext(redirect_stdout(StringIO()))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.session = incremental_sol.Session(self.root, b"synthetic private key"*2)
        self.transport = self.enterContext(patch.object(sol, "_codex"))
        from test_live_card_policy import report
        self.cards = report("PRIVATE gallery", "PRIVATE notes", "PRIVATE third")["evidence"]
        for n, card in enumerate(self.cards):
            card.update(source="youtube" if n else "twitter", stable_id=f"PRIVATE id {n}")

    def read(self, job, raw, *, invalid=False):
        self.transport.return_value = raw
        if invalid:
            with self.assertRaisesRegex(sol.RequestExhausted, "invalid-envelope"):
                self.session.read(job, self.root, None)
            result = None
        else:
            result = self.session.read(job, self.root, None)
        data = (self.root/"sol-workload.jsonl").read_text()
        self.assertNotIn("PRIVATE", data)
        return result, [e for e in map(json.loads, data.splitlines()) if e["step"] == "coverage"][-1]

    def test_mixed_packet_links_valid_siblings_once_even_on_a_cache_hit(self):
        from test_direct_pooling import direct
        one = direct("activity", "PRIVATE drawing", 1)[1]
        pair = dict(one, evidence=[dict(role="indirect", ids=[1,2])])
        invalid = dict(one, evidence=[dict(role="indirect", ids=[4])])
        job = direct_claims.investigation(self.cards)
        result, event = self.read(job, dict(findings=[one, invalid, pair]))
        a, b, c = map(incremental_sol.observation_tag, self.cards)
        self.assertEqual(event["rows"], dict(twitter=dict(cited=[a]), youtube=dict(cited=[b], uncited=[c])))
        self.assertEqual(event["rejected"], {"unknown-id": 1})
        first, second = [trace._tag(i["entry"]["panel"]) for i in result["items"]]
        self.assertEqual(event["claims"], {first:[a], second:[a,b]})
        _, cached = self.read(job, None)
        self.assertEqual(cached["claims"], event["claims"])
        self.assertEqual(cached["rows"], event["rows"])
        self.transport.assert_called_once()

    def test_unreadable_packet_distinct_from_uncited(self):
        job = direct_claims.investigation(self.cards)
        _, event = self.read(job, {"PRIVATE": []}, invalid=True)
        self.assertEqual(event["claims"], {})
        self.assertEqual(event["rejected"], {"invalid-envelope": 1})
        self.assertEqual(len(event["rows"]["youtube"]["failed"]), 2)
        self.assertEqual(len(event["rows"]["twitter"]["failed"]), 1)

    def visual_job(self):
        paths, cards, scans = [], [], {}
        for n, card in enumerate(self.cards):
            path = self.root / f"{n}.jpg"
            path.write_bytes(str(n).encode())
            paths.append(path)
            cards.append(dict(card, source="photos", image_sha256=replay.sha(path)))
            scans[card["id"]] = {"ocr":[]}
        return incremental_sol.visual_job(cards, scans, paths)

    def test_legacy_failed_batch_resumes_and_success_survives_restart(self):
        job = self.visual_job()
        key, _ = sol._request_key(job)
        name = self.session._response_name(job, key)
        self.session._put(name + ".rejected", key)
        raw = dict(observations=[dict(id=i, observation="Landscape") for i in range(1, 4)])
        result, _ = self.read(job, raw)
        self.assertEqual(len(result["observations"]), 3)
        self.read(job, None)
        self.transport.assert_called_once()

    def test_changed_pixels_cannot_reuse_an_observation(self):
        job = self.visual_job()
        job.images[1].write_bytes(b"changed")
        with self.assertRaisesRegex(sol.AnalysisError, "changed-image"):
            self.session.read(job, self.root, None)
        self.transport.assert_not_called()

    def test_incomplete_observations_are_recorded_as_failed_after_one_retry(self):
        job = self.visual_job()
        photos = job.cards
        raw = dict(observations=[dict(id=1, observation="unresolved"), dict(id=3, observation="PRIVATE view")])
        result, event = self.read(job, raw)
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(result["extraction"]["failures"], ["missing observation ids 2"] * 2)
        self.assertEqual(self.session.coverage[-1]["accepted"], 0)
        self.assertEqual(self.session.coverage[-1]["missing"], 3)
        self.assertEqual(event["rows"]["photos"], {"failed": list(map(incremental_sol.observation_tag, photos))})
        self.assertEqual(event["claims"], {})

    def test_explicit_unresolved_preserves_the_other_visual_observations(self):
        job = self.visual_job()
        photos = job.cards
        raw = dict(observations=[dict(id=1, observation="unresolved"), dict(id=2, observation="PRIVATE"),
                                 dict(id=3, observation="PRIVATE view")])
        result, event = self.read(job, raw)
        a, b, c = map(incremental_sol.observation_tag, photos)
        self.assertEqual(event["rows"]["photos"], dict(unresolved=[a], observed=[b,c]))
        self.assertEqual(result["missing"], 0)
        self.assertEqual(event["claims"], {})

    def test_global_music_claim_attributes_the_exact_actions_once(self):
        records = [dict(card, source=source, action=action, context="River · North Lights", event="river")
                   for card, (source, action) in zip(self.cards, (
                       ("apple_music", "Explicit like"), ("music_library", "Library track"),
                       ("apple_music", "Playlist item")))]
        job = direct_claims.investigation(records)
        finding = dict(target="interest_work", name="River", original="River", parent="",
                       evidence=[dict(role="targeted", ids=[1, 2])], reason="A single track.")
        _, event = self.read(job, dict(findings=[finding]))
        a, b, c = map(incremental_sol.observation_tag, records)
        self.assertEqual(event["rows"], dict(apple_music=dict(cited=[a], uncited=[c]),
                                             music_library=dict(cited=[b])))
        self.assertEqual({r[5] for r in job.payload["evidence"]}, {1})
        self.assertEqual(list(event["claims"].values()), [[a,b]])
        self.transport.assert_called_once()


if __name__=="__main__":
    import unittest
    unittest.main()
