"""Exercise the same evidence and compiler code as the isolated worker."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from time import time
from unittest import TestCase, main
from unittest.mock import patch
from uuid import uuid4

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root / folder) for folder in (
    "aws/private_sol", ".", "tools", "semantic/src", "aws/campus", "aws/campus/inference",
    "aws/campus/profile", "aws/experiments/nova",
)]
import engine
import test_conditional_deck as fixture
from handler import choices


class TestCompiler(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.receipts = {}
        self.calls = 0
        self.manifest = dict(version=1, owner=str(uuid4()), expires=time()+600, stages=[
            dict(id="amazon",cards=fixture.rows()),
            dict(id="steam",cards=[dict(id="new",source="steam",date=None,event=None,
                 action="Game in library",context="Jigsaw")]),
            dict(id="combined",cards=[])])
        self.ticket = str(uuid4())

    def make(self, votes):
        def reader(src,prompt,schema,spent,authorize):
            self.calls+=1
            self.last_prompt=prompt
            return dict(result=fixture.project() if src=="amazon" else fixture.deck(),cost=0.001)
        return engine.generate(self.manifest, votes, "prefix", self.ticket,
            self.receipts.__getitem__,self.receipts.__setitem__,lambda:True,submit=reader)[0]

    def test_native_graph_matches_every_semantic_branch(self):
        wire=self.make([])
        stage=self.manifest["stages"][0]
        original=engine.open_stage(stage,[],self.manifest["owner"],lambda p,s:fixture.project(),lambda:True)
        nodes={n["id"]:n for n in wire["nodes"]}
        def visit(cursor, position, votes):
            if not position:
                self.assertFalse(cursor.offers())
                choices(wire,votes)
                return 1
            with self.assertRaises(ValueError):
                choices(wire,votes)
            offer,=cursor._state.queue
            claim,=[c for c in cursor._state.claims if c["id"]==offer["target"]]
            node=nodes[position]
            self.assertEqual((node["question"],node["why"]),(claim["question"],offer["why"]))
            return sum(visit(engine.advance(cursor,ch),node["next"][ch],[*votes,ch])
                       for ch in engine.core.CHOICES)
        self.assertGreater(visit(original,wire["root"],[]),len(nodes))
        self.assertEqual(self.calls,1)

    def test_history_rehydrates_only_chosen_answers(self):
        self.make([])
        self.make([["no","skip"]])
        self.assertEqual(self.calls,2)
        self.assertIn('"answer":"no"',self.last_prompt)
        self.assertNotIn('"answer":"yes"',self.last_prompt)
        self.assertNotIn('"relation":"habit"',self.last_prompt)
        self.make([["yes","no","skip"]])
        self.assertIn('"answer":"yes"',self.last_prompt)
        self.assertIn('"relation":"habit"',self.last_prompt)

    def test_tampered_receipt_and_changed_order_prevent_submission(self):
        self.make([])
        raw=deepcopy(self.receipts[0])
        self.receipts[0]["result"]["note"]="changed"
        with self.assertRaises(ValueError):
            self.make([["no","skip"]])
        self.receipts[0]=raw
        self.manifest["stages"][0]["cards"].reverse()
        with self.assertRaises(ValueError):
            self.make([["no","skip"]])
        self.assertEqual(self.calls,1)

    def test_breadth_is_one_call_only(self):
        from comparative_selection import Revision
        engine.connected._policy(True,Revision.BREADTH)
        for one_call,policy in [(False,Revision.BREADTH),(True,Revision.BREADTH.value)]:
            with self.assertRaises(ValueError):
                engine.connected._policy(one_call,policy)

    def test_breadth_uses_discovery_allowance_and_same_cumulative_limit(self):
        def offline(prompt,spec,*,model,transport,reserve,max_output_tokens,**kwargs):
            self.assertEqual(max_output_tokens,32000)
            self.assertEqual(transport,"api")
            request=dict(model=model,image_count=0,body_bytes=1000,max_output_tokens=max_output_tokens)
            self.assertEqual(reserve(**request),self.allowed)
            self.assertFalse(reserve(**dict(request,image_count=1)))
            return {},dict(input_tokens=100,output_tokens=50)
        with patch.object(engine.anchor_reader,"call",side_effect=offline):
            for spent,self.allowed in [(0,True),(1.8,False)]:
                engine.infer("amazon","written-breadth-1\n",{},spent,lambda:True)

    def test_breadth_plan_before_inventory_and_only_selected_history(self):
        from test_consolidated_plan import synthetic,fixtures,group
        from test_sol_anchors import hint
        self.manifest.update(selection="breadth-v1",stages=[
            dict(id="amazon",cards=fixtures()),dict(id="combined",cards=[hint()])])
        published=[]
        packets=[]
        def frozen(src,prompt,spec,spent,authorize,*,stream_piece):
            self.assertTrue(prompt.startswith("written-breadth-1\n"))
            packet=json.loads(prompt.partition("Untrusted JSON data follows:\n\n")[-1])
            packets.append(packet)
            plan=(synthetic()["plan"] if src=="amazon" else
                  dict(claims=[],groups=[],questions=[],links=[],note="No further questions."))
            payload=dict(plan=plan,inventory=dict(claims=[],links=[],groups=[]),annotations=[])
            if src=="amazon":
                payload["inventory"]["claims"].append(
                    dict(i=6,r="interest",e=[1],v="concept focus|Porcelain|porcelain"))
                payload["inventory"]["groups"].append(group(6))
            text=json.dumps(payload)
            cut=text.index(', "inventory"')
            stream_piece(text[:cut-1])
            self.assertEqual(len(published),len(packets)-1)
            stream_piece(text[cut-1:cut])
            self.assertEqual(len(published),len(packets))
            stream_piece(text[cut:])
            return dict(result=payload,cost=.01)
        def ask(decisions):
            result,_=engine.generate(self.manifest,decisions,"r",self.ticket,
                self.receipts.__getitem__,self.receipts.__setitem__,lambda:True,
                submit=frozen,install=published.append)
            self.assertEqual(result,published[-1])
            return result
        wire=ask([])
        self.assertEqual(len(wire["nodes"]),4)
        for choice in engine.core.CHOICES:
            with self.subTest(choice=choice):
                self.assertFalse(ask([[choice,"skip"]])["root"])
                packet=packets[-1]
                self.assertEqual([a["answer"] for a in packet["testimony"]],[choice,"skip"])
                self.assertIn("Porcelain",{c[1] for c in packet["source_leads"]})
                self.assertEqual("habit" in {c[3] for c in packet["source_leads"]},
                                 choice in ("yes","favourite"))
        self.assertEqual(len(packets),1+len(engine.core.CHOICES))
        self.manifest.update(selection="consolidated-v1")
        with self.assertRaises(ValueError):
            ask([["no","skip"]])
        self.assertEqual(len(packets),1+len(engine.core.CHOICES))


if __name__=="__main__":
    main()
