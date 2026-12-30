"""Guard checks using synthetic screened snapshots and a fake offline transport."""
from contextlib import redirect_stdout
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import consolidation_run as run
from test_adaptive_plan import example,fixtures
from test_sol_anchors import hint


class Checks(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.enterContext(patch.object(sys,"path",list(sys.path)))
        self.enterContext(redirect_stdout(None))
        root=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.dest=root/"consolidated"
        self.enterContext(patch.object(run,"DEST",self.dest))
        self.enterContext(patch.object(run,"BASE",root/"sim"))
        self.enterContext(patch.object(run.adaptive,"DEST",root/"previous"))
        self.size=self.enterContext(patch.object(run.base,"size",return_value=(100,300)))
        self.api=self.enterContext(patch.object(run.anchor_reader,"call",side_effect=self.provider))
        self.raw=dict(owner=str(uuid4()),simulation=True,version=1,expires=time()+3600,
                      stages=[dict(id="amazon",name="Shop",cards=fixtures()),
                              dict(id="combined",name="Joint",cards=[hint()])])
        self.coverage=dict(amazon=dict(detail=4),combined=dict(detail=1))
        self.projection=self.enterContext(patch("discovery_inputs.build",
                                          return_value=(self.raw,self.coverage)))
        for folder in (run.BASE,run.adaptive.DEST):
            folder.mkdir(mode=0o700)
        run.base.save("state.json",dict(simulation=True,manifest=run.digest(self.raw)),directory=run.BASE)
        run.base.save("input.json",self.raw,directory=run.BASE)
        run.adaptive.put("input.json",dict(self.raw,selection=run.adaptive.POLICY.value))
        run.adaptive.put("coverage.json",self.coverage)
        self.manifest=run.freeze()
        self.stop_after_plan=False

    def provider(self,prompt,schema,*,model,reserve,max_output_tokens,stream_piece,stream_status,**kwargs):
        i=self.api.call_count-1
        self.assertEqual(max_output_tokens,32000)
        self.assertTrue(reserve(model=model,image_count=0,body_bytes=1000,
                                max_output_tokens=max_output_tokens))
        self.assertTrue((self.dest/f"hold-{i}.json").exists())
        result=deepcopy(run.EMPTY)
        if i==0:
            result["plan"].update(example()["plan"])
            result["plan"]["groups"]=[dict(target=q["target"],scope="personal",choice=0,
                                            members=[],why=q["why"],rival=q["rival"])
                                      for q in result["plan"]["questions"]]
            result["inventory"]["claims"].append(
                dict(i=6,s="Porcelain",r="interest",f="concept",b="focus",c="porcelain",e=[1]))
            result["inventory"]["groups"].append(
                dict(target=6,scope="personal",choice=0,members=[1,5],
                     why="A specific material.",rival="Bought for someone else."))
        else:
            packet=json.loads(prompt.partition("Untrusted JSON data follows:\n\n")[-1])
            self.assertEqual([a["answer"] for a in packet["testimony"]],["yes","yes"])
            self.assertIn("Porcelain",{lead[1] for lead in packet["source_leads"]})
        body=json.dumps(result)
        cut=body.index(', "inventory"')
        stream_piece(body[:cut-1])
        self.assertFalse((self.dest/f"ready-{i}.json").exists())
        stream_piece(body[cut-1:cut])
        self.assertTrue((self.dest/f"ready-{i}.json").exists())
        if self.stop_after_plan:
            stream_status("incomplete",dict(input_tokens=125,output_tokens=max_output_tokens))
            raise TimeoutError
        stream_piece(body[cut:])
        usage=dict(input_tokens=125,output_tokens=100,cached_input_tokens=0,reasoning_tokens=28)
        stream_status("completed",usage)
        return result,usage

    def test_study_uses_exact_projection_and_isolated_output(self):
        self.assertEqual(self.manifest,dict(self.raw,selection=run.POLICY.value))
        self.assertEqual(run.read(self.dest/"coverage.json"),self.coverage)
        self.projection.return_value=self.raw,{}
        with self.assertRaises(ValueError):
            run.freeze()
        self.projection.return_value=dict(self.raw,owner=str(uuid4())),self.coverage
        with self.assertRaises(ValueError):
            run.freeze()
        self.api.assert_not_called()

    def test_one_allowance_for_this_trial_only(self):
        key=run.digest(self.manifest)
        self.assertEqual(run.ceiling(key),2)
        for bad in (True,float("inf"),float("nan"),1.99,3.01):
            with self.assertRaises(ValueError):
                run.authorize(self.manifest,bad)
        run.authorize(self.manifest,3)
        run.authorize(self.manifest,3)
        self.assertEqual(run.ceiling(key),3)
        with self.assertRaises(ValueError):
            run.ceiling("other")
        with self.assertRaises(ValueError):
            run.authorize(self.manifest,2.5)
        self.assertEqual(run.adaptive.ceiling(key),2)
        self.assertEqual(run.bench.CEILING,2)
        self.api.assert_not_called()

    def test_exact_replay_and_no_second_submission(self):
        run.main(["check"])
        self.api.assert_not_called()
        self.assertFalse(list(self.dest.glob("hold-*")))
        run.main(["submit","--authorized-ceiling","3"])
        before=run.read(self.dest/"wire.json")
        metrics=run.read(self.dest/"metrics.json")
        self.assertTrue(metrics["finished"])
        self.assertEqual(metrics["completed"][0]["proposals"],6)
        self.assertEqual(metrics["completed"][0]["votes"],["yes","yes"])
        self.assertEqual(metrics["completed"][0]["nodes"],4)
        self.assertEqual(metrics["policy"],run.POLICY.value)
        for mode in ("submit","replay"):
            self.assertEqual([item[-1] for item in run.run(self.manifest,mode)],before)
        self.assertEqual(self.api.call_count,2)
        self.assertEqual(len(list(self.dest.glob("usage-*"))),2)
        self.assertFalse(list(run.adaptive.DEST.glob("hold-*")))

    def test_partial_after_truncation_never_retries_or_commits(self):
        self.stop_after_plan=True
        with self.assertRaises(TimeoutError):
            run.run(self.manifest,"submit")
        self.assertFalse((self.dest/"wire.json").exists())
        self.assertEqual(run.run(self.manifest,"replay",partial=True),[])
        self.assertEqual(run.read(self.dest/"usage-0.json")["status"],"incomplete")
        with self.assertRaises(ValueError):
            run.run(self.manifest,"submit")
        self.assertEqual(self.api.call_count,1)
        self.assertFalse((self.dest/"hold-1.json").exists())

    def test_budget_block_without_hold_or_call(self):
        self.size.return_value=(1_000_000,1_200_000)
        with self.assertRaisesRegex(ValueError,"Insufficient reserve"):
            run.run(self.manifest,"submit")
        self.api.assert_not_called()
        self.assertFalse(list(self.dest.glob("hold-*")))

    def test_changed_installation_blocks_progress(self):
        run.run(self.manifest,"submit")
        run.put("ready-0.json",{},True)
        for mode in ("submit","replay"):
            with self.assertRaises(ValueError):
                run.run(self.manifest,mode)
        self.assertEqual(self.api.call_count,2)

    def test_orphaned_usage_blocks_retry(self):
        run.put("usage-0.json",dict(status="uncertain"))
        with self.assertRaisesRegex(ValueError,"Missing hold"):
            run.run(self.manifest,"submit")
        self.api.assert_not_called()

    def test_frozen_audit_and_private_exports(self):
        import consolidation_audit as audit
        import consolidation_export as export
        import consolidation_report as report
        import consolidation_review as review
        results=run.run(self.manifest,"submit")
        with patch.object(audit,"DEST",self.dest):
            checked=audit.audit()
        self.assertEqual(checked["verified"],2)
        self.assertTrue(all(s["worker_reservation"]["allowed"] for s in checked["stages"]))
        self.assertEqual(checked["stages"][1]["worker_reservation"]["output_cap"],32000)
        self.assertEqual(checked["stages"][1]["earlier_votes"],2)
        self.assertEqual(checked["stages"][0]["paths"],16)
        data=dict(stages=[export.normalize(r,self.coverage[r[0]["id"]]) for r in results])
        self.assertIn("Porcelain",report.render(data))
        self.assertIn("Porcelain",report.markdown(data))
        self.assertEqual(5,len(data["stages"][0]["groups"]))
        comparison=export.paired("fixture",data,data,self.dest/"matched")
        self.assertEqual(comparison["totals"]["retained"]["recall"],1)
        self.assertEqual(review.draw(data,2),review.draw(data,2))
        self.assertEqual(self.api.call_count,2)

    def test_review_binds_short_report_to_full_wire_and_rejects_changed_card(self):
        import consolidation_export as export
        import consolidation_review as review
        import consolidation_results as results
        batch=run.run(self.manifest,"submit")
        first=batch[0]
        data=dict(stages=[export.normalize(first,self.coverage[first[0]["id"]])])
        wire=[deepcopy(first[-1])]
        run.adaptive.put("partial-report.json",data)
        run.adaptive.put("partial-wire.json",wire)
        run.put("partial-report.json",data)
        run.put("partial-wire.json",wire)
        with patch.object(review,"DEST",self.dest),patch.object(results,"DEST",self.dest):
            review.prepare(sample_only=True)
            n=review.prepare()["sample"]
            self.assertEqual(n,data["stages"][0]["retained"])
            before=run.read(self.dest/"pairs.json")
            run.put("report.json",dict(stages=data["stages"]+
                [export.normalize(batch[1],self.coverage["combined"])]))
            self.assertEqual(run.read(self.dest/"wire.json"),[b[-1] for b in batch])
            review.prepare()
            self.assertEqual(before,run.read(self.dest/"pairs.json"))
            label,=run.read(self.dest/"pair-key.json")["key"]
            src=first[0]["id"]
            for i in (1,2):
                run.put(f"judge-{i}.json",[dict(source=src,opening=label,overall="tie",reason="Test.")])
            sample=run.read(self.dest/"sample.json")["sample"]
            run.put("retention-check.json",[dict(source=s,previous=k,current=k,rating="same")
                                            for s,k in sample])
            self.assertEqual(results.quality(),dict(opening={"New":1},overall={"Tie":1},sample={"same":n}))
            wire[0]["nodes"][0]["question"]="Changed?"
            run.put("wire.json",wire,True)
            with self.assertRaises(ValueError):
                review.prepare()
        self.assertEqual(self.api.call_count,2)
