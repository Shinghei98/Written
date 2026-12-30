"""Network-free tests for delivery, paid-call recovery and the owner report."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import discovery_run as run
from discovery_export import make_stage, _csv, _catalogue, _verify_spending
from discovery_report import render
from test_discovery_deck import sample
from test_sol_anchors import card


class Checks(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        dest=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(run,"DEST",dest))
        self.enterContext(patch.object(run,"size",return_value=(100,250)))
        self.api=self.enterContext(patch.object(run.anchor_reader,"call",side_effect=self.mock))
        self.timeout=False
        self.input=dict(simulation=True,owner=str(uuid4()),stages=[
            dict(id="amazon",name="Bookshop",cards=[card(1,context="Pottery kiln"),
                 card(2,context="Ceramics book")]),
            dict(id="photos",name="Pictures",cards=[dict(event="shared",context="Chess set")])])

    def mock(self,prompt,schema,*,model,reserve,max_output_tokens,**kwargs):
        self.assertTrue(reserve(model=model,image_count=0,body_bytes=512,max_output_tokens=max_output_tokens))
        if self.timeout:
            raise TimeoutError
        return sample(),dict(input_tokens=96,output_tokens=512)

    def get(self,doc=None,prompt="hello",submit=True):
        return run.obtain(0,"amazon",prompt,{},run.digest(doc or self.input),0.,lambda:True,submit)

    def test_replay_exact_only(self):
        expected=self.get()
        self.assertEqual(self.get(submit=False),expected)
        with self.assertRaises(ValueError):
            self.get(prompt="changed")
        self.api.assert_called_once()

    def test_replay_ledger_rounding_and_stage_identity(self):
        rows=[dict(source=str(n),cost=.1,usage={}) for n in range(10)]
        totals=dict(cost=0.,completed=deepcopy(rows))
        for r in rows:
            totals["cost"]+=r["cost"]
        results=[(None,r,None,None,dict(source=r["source"])) for r in rows]
        _verify_spending(results,totals)
        with self.assertRaises(ValueError):
            _verify_spending(results,dict(totals,cost=1.))
        totals["completed"].reverse()
        with self.assertRaises(ValueError):
            _verify_spending(results,totals)

    def test_never_submit_with_missing_receipt(self):
        self.timeout=True
        with self.assertRaises(TimeoutError):
            self.get()
        with self.assertRaises(ValueError):
            self.get()
        self.api.assert_called_once()

    def test_budget_extension_cannot_transfer_between_simulations(self):
        key=run.digest(self.input)
        self.assertEqual(run.budget(key),run.bench.CEILING)
        run.save("budget.json",dict(manifest=key,usd=run.bench.CEILING+0.5))
        self.assertEqual(run.budget(key),run.bench.CEILING+0.5)
        with self.assertRaises(ValueError):
            run.budget(run.digest(dict(self.input,owner=str(uuid4()))))
        self.api.assert_not_called()

    def test_historical_direct_api_routes_keep_their_caps(self):
        for prompt,src,cap in (("written-discovery-1\nTitle","shop",32000),
                               ("old","shop",9000),("old","combined",14000)):
            self.api.side_effect=None
            self.api.return_value=({},dict(input_tokens=100,output_tokens=1))
            run.engine.infer(src,prompt,{},0,lambda:True)
            self.assertEqual(self.api.call_args.kwargs["max_output_tokens"],cap)

    def test_change_only_future_photo_events(self):
        first=self.get()
        run.save("original-events.json",self.input)
        changed=deepcopy(self.input)
        changed["stages"][1]["cards"][0]["event"]=None
        run.save("input.json",changed)
        self.assertEqual(first,self.get(changed))
        with self.assertRaises(ValueError):
            run._same_prefix(self.input,changed,1)
        for index in range(2):
            wrong=deepcopy(changed)
            wrong["stages"][index]["cards"][0]["context"]="Unknown"
            run.save("input.json",wrong,update=True)
            with self.assertRaises(ValueError):
                self.get(wrong)
        self.api.assert_called_once()

    def test_proposal_and_all_answer_paths_export(self):
        st=self.input["stages"][0]
        first=run.engine.open_stage(st,[],self.input["owner"],lambda p,s:sample(),
                                    lambda:True,comparative=run.POLICY)
        wire=run.engine.compile_deck(first,st["id"],"revision","ticket")
        final=run.engine.finish(first,["yes","no"])
        result=make_stage(st,dict(result=sample(),seconds=1.,cost=0.),first,final,wire,
                          dict(detail=2,action_only=0))
        self.assertEqual(result["retained"],3)
        self.assertEqual(result["claims"][-1]["status"],"strengthened")
        self.assertFalse(result["claims"][-1]["question"])
        self.assertEqual(len(result["effects"]),2)
        for effect in result["effects"]:
            self.assertEqual(set(effect["answers"]),set(run.engine.core.CHOICES))
        parent=next(e for e in result["effects"] if e["claim"]==1)
        self.assertIn("(habit)"," ".join(parent["answers"]["yes"]))
        self.assertIn("unresolved → strengthened"," ".join(parent["answers"]["favourite"]))
        self.assertNotIn("(habit)"," ".join(parent["answers"]["no"]))
        report=dict(stages=[result])
        self.assertIn("Ceramics book",render(report))
        self.assertNotIn("local-private-",render(report))
        self.assertIn("Ceramics book",_csv(report))
        self.api.assert_not_called()

    def test_ambiguous_card_not_displayed_as_active(self):
        st=self.input["stages"][0]
        payload=sample()
        payload["options"][0]["witness"]=2
        first=run.engine.open_stage(st,[],self.input["owner"],lambda p,s:payload,
                                     lambda:True,comparative=run.POLICY)
        wire=run.engine.compile_deck(first,st["id"],"revision","ticket")
        result=make_stage(st,dict(result=payload,seconds=1.,cost=0.),first,
                          run.engine.finish(first,[]),wire,dict(detail=2,action_only=0))
        self.assertEqual(result["retained"],2)
        self.assertEqual(result["wire"]["nodes"],[])
        self.assertIn("Card withheld",result["claims"][0]["reason"])
        self.assertEqual(result["claims"][1]["status"],"excluded")
        for view in (_catalogue, _csv, render):
            output=view(dict(stages=[result]))
            self.assertIn("Card withheld",output)
            self.assertIn(payload["options"][0]["question"],output)

    def test_nonunique_and_missing_card_targets_are_not_bound_to_claims(self):
        st=self.input["stages"][0]
        payload=sample()
        opt=payload["options"][0]
        payload["options"].extend([dict(opt,question="Was it yours?"),
                                  dict(opt,target=81,question="Did you keep it?")])
        first=run.engine.open_stage(st,[],self.input["owner"],lambda p,s:payload,
                                    lambda:True,comparative=run.POLICY)
        wire=run.engine.compile_deck(first,st["id"],"revision","ticket")
        coverage=dict(rows=2,detail=2,action_only=0,actions={"Ordered":2},details_by_action={"Ordered":2})
        result=make_stage(st,dict(result=payload,seconds=1.,cost=0.),first,
                          run.engine.finish(first,[]),wire,coverage)
        self.assertEqual([o["target"] for o in result["unbound"]],[1,1,81])
        self.assertEqual(result["claims"][0]["question"],"")
        body=render(dict(stages=[result]))
        self.assertIn("Evidence by action",body)
        for view in (body,_catalogue(dict(stages=[result]))):
            for option in payload["options"]:
                self.assertIn(option["question"],view)
