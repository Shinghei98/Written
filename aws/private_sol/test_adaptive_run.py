"""Simulated transport. No model, profile key, personal records or network."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import adaptive_run as ar
from test_adaptive_plan import fixtures, example
from test_sol_anchors import hint
from adaptive_export import normalized, branch_table
import adaptive_export as export
from adaptive_offline import separate, unpack

class Checks(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.dest=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(ar,"DEST",self.dest))
        self.enterContext(patch.object(ar.base,"size",return_value=(100,300)))
        self.api=self.enterContext(patch.object(ar.anchor_reader,"call",side_effect=self.mock))
        self.owner=str(uuid4())
        self.m=dict(owner=self.owner,version=1,simulation=True,selection=ar.POLICY.value,
                    expires=time()+3600,stages=[dict(id="amazon",name="Shop",cards=fixtures()),
                                               dict(id="combined",name="Personality",cards=[hint()])])
        self.enterContext(patch.object(ar,"BASE",self.dest))
        ar.put("state.json",dict(simulation=True,manifest=ar.digest(self.m)))
        ar.put("input.json",self.m)
        self.requests=[]
        self.interrupted=False

    def mock(self,prompt,schema,*,model,reserve,max_output_tokens,stream_status,stream_piece,**kwargs):
        n=len(self.requests)
        self.assertTrue(reserve(model=model,image_count=0,body_bytes=8192,max_output_tokens=max_output_tokens))
        data=json.loads(prompt.partition("Untrusted JSON data follows:\n\n")[-1])
        self.requests.append(data)
        value=example() if n==0 else ar.EMPTY
        body=json.dumps(value)
        cut=body.index(', "annotations"')
        stream_piece(body[:cut-1])
        ready=self.dest/f"ready-{n}.json"
        self.assertFalse(ready.exists())
        stream_piece(body[cut-1:cut])
        self.assertTrue(ready.exists())
        self.assertTrue((self.dest/f"hold-{n}.json").exists())
        if self.interrupted:
            stream_status("uncertain",{})
            raise TimeoutError
        stream_piece(body[cut:])
        usage=dict(input_tokens=122,output_tokens=201,reasoning_tokens=31,cached_input_tokens=0)
        stream_status("completed",usage)
        return value,usage

    def test_private_transport_and_replay(self):
        r=ar.run(self.m,"submit")
        self.assertEqual(self.api.call_count,2)
        self.assertEqual(len(self.requests[1]["testimony"]),2)
        self.assertEqual(len(self.requests[1]["source_leads"]),5)
        self.assertEqual([s[-1] for s in r],[s[-1] for s in ar.run(self.m,"submit")])
        self.assertEqual([s[-1] for s in r],[s[-1] for s in ar.run(self.m,"replay")])
        self.assertEqual(self.api.call_count,2)
        stage=normalized(r[0],dict(detail=4,action_only=0))
        self.assertIn("Offer only after No",stage["claims"][2]["reason"])
        md=branch_table(dict(stages=[stage]))
        self.assertIn("Q1",md)
        self.assertIn("B1",md)
        self.assertIn("strengthened",md)
        self.assertIn("weakened",md)
        self.assertLess(stage["ready_seconds"],stage["seconds"])

    def test_no_retry_after_stream_cut_or_handoff(self):
        self.interrupted=True
        with self.assertRaises(TimeoutError):
            ar.run(self.m,"submit")
        with self.assertRaises(ValueError):
            ar.run(self.m,"submit")
        self.assertEqual(self.api.call_count,1)
        self.assertFalse((self.dest/"live-receipt-0.json").exists())
        self.assertFalse((self.dest/"hold-1.json").exists())

    def test_corrupt_installation_rejected(self):
        ar.run(self.m,"submit")
        ar.put("ready-0.json",dict(root=0,nodes=[]),True)
        with self.assertRaises(ValueError):
            ar.run(self.m,"submit")
        self.assertEqual(self.api.call_count,2)

    def test_failed_stage_spend_is_separate_and_bound_to_the_exact_packet(self):
        self.enterContext(patch.object(export,"DEST",self.dest))
        def capped(*args,**kwargs):
            if not self.requests:
                return self.mock(*args,**kwargs)
            n=kwargs["max_output_tokens"]
            self.assertTrue(kwargs["reserve"](model=kwargs["model"],image_count=0,
                                             body_bytes=8192,max_output_tokens=n))
            kwargs["stream_status"]("incomplete",dict(input_tokens=100,output_tokens=n))
            raise TimeoutError
        self.api.side_effect=capped
        with self.assertRaises(TimeoutError):
            ar.run(self.m,"submit")
        rows=ar.run(self.m,"replay",partial=True)
        metrics=ar.read(self.dest/"metrics.json")
        actual=export.interruption(self.m,rows,metrics)
        self.assertEqual(actual["cost"],ar.engine.price(100,actual["output_tokens"]))
        self.assertEqual(actual["source"],"combined")
        self.assertEqual(len(rows),1)
        self.assertNotIn("combined",[v["source"] for v in metrics["completed"]])
        forged=ar.read(self.dest/"usage-1.json")
        ar.put("usage-1.json",dict(forged,stamp="changed"),True)
        with self.assertRaises(ValueError):
            export.interruption(self.m,rows,metrics)
        self.assertEqual(self.api.call_count,2)

    def test_grouped_clues_and_interpretations_round_trip_in_order(self):
        rows=[["A · B","interest","unresolved","interest · A · B · focus · A · clue"],
              ["B","interest","unresolved","interest · B · focus"],
              ["C","experience","confirmed","Earlier explanation"],
              ["D","context","denied",""]]
        self.assertEqual(unpack(ar.policy._group_leads(rows)),rows)
        p=example()
        p["plan"]["claims"].append(dict(p["plan"]["claims"][0],i=6))
        p["plan"]["links"]=[dict(i=6,against=[4],testimony=[])]
        self.assertEqual(ar.policy.expand(separate(p)),ar.policy.expand(p))

    def test_complete_graph_before_inventory_does_not_commit_a_cut_response(self):
        saved={}
        published=[]
        def cut(src,prompt,schema,spent,authorize,*,stream_piece):
            graph=separate(example())["plan"]
            stream_piece('{"plan":'+ar.encode(graph)+',"inventory":{"claims":[')
            self.assertEqual(len(published),1)
            self.assertTrue(published[0]["root"])
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            ar.engine.generate(dict(self.m,selection=ar.Revision.DECK_FIRST.value),[],"r","t",
                              saved.__getitem__,saved.__setitem__,lambda:True,
                              submit=cut,install=published.append)
        self.assertFalse(saved)
        self.api.assert_not_called()

    def test_streaming_worker_uses_only_selected_votes(self):
        saved={}
        published=[]
        def submit(src,prompt,schema,spent,authorize,*,stream_piece):
            packet=json.loads(prompt.partition("Untrusted JSON data follows:\n\n")[-1])
            self.requests.append(packet)
            result=example() if src=="amazon" else deepcopy(ar.EMPTY)
            if "inventory" in schema["properties"]:
                self.assertTrue(prompt.startswith("written-adaptive-3"))
                self.assertEqual(list(schema["properties"]),["plan","inventory","annotations"])
                self.assertEqual("Do not copy or paraphrase unchanged" in prompt,src=="combined")
                result["inventory"]=dict(claims=[],links=[])
                if src=="amazon":
                    result["inventory"]["claims"].append(
                        dict(i=6,s="Porcelain",r="interest",f="concept",b="focus",c="porcelain",e=[1]))
            stream_piece(json.dumps(result))
            self.assertEqual(len(published),len(self.requests))
            return dict(result=result,cost=.01)
        for version in (ar.Revision.ADAPTIVE, ar.Revision.ADAPTIVE_EXAMPLES, ar.Revision.DECK_FIRST):
            manifest=dict(self.m, selection=version.value)
            def ask(decisions):
                return ar.engine.generate(manifest,decisions,"a","b",saved.__getitem__,saved.__setitem__,
                                        lambda:True,submit=submit,install=published.append)[0]
            for answer in ar.engine.core.CHOICES:
                with self.subTest(version=version,answer=answer):
                    saved.clear()
                    self.requests.clear()
                    published.clear()
                    self.assertEqual(ask([]),published[0])
                    self.assertEqual(ask([[answer,"skip"]]),published[1])
                    packet=self.requests[1]
                    self.assertEqual("Porcelain" in {v[1] for v in packet["source_leads"]},
                                     version is ar.Revision.DECK_FIRST)
                    self.assertEqual([v["answer"] for v in packet["testimony"]],[answer,"skip"])
                    self.assertEqual("habit" in {v[3] for v in packet["source_leads"]},
                                     answer in ("yes","favourite"))
                    self.assertEqual(len(self.requests),2)
        self.api.assert_not_called()

    def test_nonadaptive_install_callback_not_enabled(self):
        with self.assertRaises(ValueError):
            ar.engine.generate(dict(self.m,selection="conditional-v1"),[],"a","b",
                None,None,lambda:True,install=lambda w:None)
        self.api.assert_not_called()
