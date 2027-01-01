"""Exercise the same evidence and compiler code as the isolated worker."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from time import time
from unittest import TestCase, main
from unittest.mock import MagicMock, patch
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
        for revision in (Revision.BREADTH,Revision.PIVOTAL,Revision.HYBRID):
            engine.connected._policy(True,revision)
            for one_call,policy in [(False,revision),(True,revision.value)]:
                with self.assertRaises(ValueError):
                    engine.connected._policy(one_call,policy)

    def test_breadth_uses_discovery_allowance_and_same_cumulative_limit(self):
        def offline(prompt,spec,*,model,transport,reserve,max_output_tokens,**kwargs):
            self.assertEqual(transport,"api")
            payload=engine.anchor_reader._request(model,prompt,spec,(),max_output_tokens)
            request=dict(model=model,image_count=0,body_bytes=len(payload),max_output_tokens=max_output_tokens)
            self.assertFalse(reserve(**dict(request,body_bytes=len(payload)+1)))
            self.assertFalse(reserve(**dict(request,image_count=1)))
            self.assertTrue(reserve(**request))
            self.assertFalse(reserve(**request))
            return {},dict(input_tokens=100,output_tokens=50)
        with patch.object(engine.anchor_reader,"call",side_effect=offline) as submit, \
             patch.object(engine,"count_input",side_effect=AssertionError) as remote, \
             patch.object(engine.local_counter,"count",return_value=101) as counter:
            for spent in (0,1.8):
                hold=engine.infer("amazon","written-breadth-1\n",{},spent,lambda:True)["reservation"]
                self.assertEqual(hold["counted"],spent>0)
                self.assertEqual(hold["count_method"],"o200k_base" if spent else "bytes")
                self.assertEqual(hold["output_cap"]==32000,spent==0)
                self.assertLessEqual(hold["reserved_total"],2)
                if spent:
                    self.assertEqual(hold["input_bound"],107+engine.INPUT_MARGIN)
                    self.assertGreater(hold["reserved_total"]+engine.price(0,1),2)
            for invalid in (1.99,2,3,-1,float("inf"),float("nan")):
                with self.assertRaises(ValueError):
                    engine.infer("amazon","written-breadth-1\n",{},invalid,lambda:True)
            for spent in (0,1.8):
                hold=engine.infer("amazon",engine.PIVOTAL_PREFIX,{},spent,lambda:True)["reservation"]
                self.assertEqual(hold["counted"],spent>0)
                self.assertEqual(hold["count_method"],"o200k_base" if spent else "bytes")
                self.assertEqual(hold["output_cap"]==32000,spent==0)
                self.assertLessEqual(hold["reserved_total"],2)
            self.assertEqual(submit.call_count,4)
            self.assertEqual(counter.call_count,2)
            remote.assert_not_called()

    def test_hybrid_reservation_is_held_until_joint_for_every_source(self):
        def reserve(source,spent):
            return engine.reservation(engine.HYBRID_PREFIX,{},spent,32000,lambda:True,
                                      source=source,streaming=True)
        with patch.object(engine,"count_input",side_effect=AssertionError), \
             patch.object(engine.local_counter,"count",return_value=100):
            hold=reserve("example",1.30)
            self.assertEqual(hold["joint_reserve"],engine.JOINT_RESERVE/engine.UNITS)
            self.assertLessEqual(hold["reserved_total"],2)
            self.assertGreater(hold["reserved_total"]+engine.price(0,1),2)
            self.assertEqual(hold,reserve("other",1.30))
            with self.assertRaises(ValueError):
                reserve("example",1.45)
            with self.assertRaises(ValueError):
                reserve(None,0)
            final=reserve("combined",1.65)
            self.assertEqual(final["joint_reserve"],0)
            self.assertGreaterEqual(final["output_cap"],16000)
            with self.assertRaises(ValueError):
                reserve("combined",1.81)

    def test_underfunded_unavailable_and_withdrawn_counts_fail_closed(self):
        with patch.object(engine.anchor_reader,"call") as submit:
            for count in (800000,0,-2,True,None):
                with patch.object(engine.local_counter,"count",return_value=count),self.assertRaises(ValueError):
                    engine.infer("combined","written-breadth-1\n",{},1.72,lambda:True)
            with patch.object(engine.local_counter,"count",side_effect=TimeoutError),self.assertRaises(TimeoutError):
                engine.infer("combined","written-breadth-1\n",{},1.72,lambda:True)
            with patch.object(engine.local_counter,"count") as count,self.assertRaises(ValueError):
                engine.infer("combined","written-breadth-1\n",{},1.72,lambda:False)
            count.assert_not_called()
            submit.assert_not_called()

    def test_missing_local_vocabulary_does_not_submit_or_use_provider_count(self):
        local=engine.local_counter
        local.encoder.cache_clear()
        with patch.object(local,"verified",side_effect=ValueError("Missing resource")), \
             patch.object(engine,"count_input",side_effect=AssertionError), \
             patch.object(engine.anchor_reader,"call") as submit, self.assertRaises(ValueError):
            engine.infer("combined","written-breadth-1\n",{},1.72,lambda:True)
        submit.assert_not_called()

    def test_legacy_budget_uses_original_provider_count(self):
        with patch.object(engine,"count_input",return_value=150) as remote, \
             patch.object(engine.local_counter,"count",side_effect=AssertionError):
            hold=engine.reservation("written-consolidated-1\n",{},1.75,32000,
                                    lambda:True,streaming=True)
        remote.assert_called_once()
        self.assertEqual(hold["input_bound"],150+engine.INPUT_MARGIN)
        self.assertEqual(hold["count_method"],"provider")

    def test_breadth_checks_stream_envelope_and_rejects_usage_over_hold(self):
        prompt, schema = "written-breadth-1\nExample", {"type":"object"}
        def offline(text,spec,*,model,reserve,max_output_tokens,**kw):
            actual=engine.anchor_reader._request(model,text,spec,(),max_output_tokens,stream=True)
            self.assertTrue(reserve(model=model,image_count=0,body_bytes=len(actual),
                                    max_output_tokens=max_output_tokens))
            return {},dict(input_tokens=engine.INPUT_MARGIN+106,output_tokens=1)
        with patch.object(engine,"count_input",side_effect=AssertionError), \
             patch.object(engine.local_counter,"count",return_value=100) as counter, \
             patch.object(engine.anchor_reader,"call",side_effect=offline) as submit, \
             self.assertRaisesRegex(ValueError,"Usage outside reservation"):
            engine.infer("combined",prompt,schema,1.75,lambda:True,stream_piece=lambda _:None)
        counter.assert_called_once_with(
            engine.anchor_reader._request(engine.core.SOL,prompt,schema,(),32000,stream=True))
        submit.assert_called_once()

    def test_count_preserves_order_and_never_generates(self):
        keys={"WRITTEN_PROFILE_OPENAI_PROJECT":"test-project",
              "WRITTEN_PROFILE_OPENAI_API_KEY":"test-only"}
        schema=dict(type="object",properties={"z":{},"a":{}})
        raw=engine.anchor_reader._request(engine.core.SOL,"hello",schema,(),32000,stream=True)
        packet=json.loads(raw)
        with patch.dict(engine.os.environ,keys,clear=True),patch.object(engine,"HTTPSConnection") as connect:
            client=connect.return_value
            response=client.getresponse.return_value.__enter__.return_value
            response.status=200
            response.getheader.return_value="application/json; charset=UTF-8"
            response.read.return_value=b'{"object":"response.input_tokens","input_tokens":140}'
            self.assertEqual(engine.count_input(packet),140)
            connect.assert_called_once_with("us.api.openai.com",timeout=20)
            self.assertEqual(client.request.call_args.args,("POST","/v1/responses/input_tokens"))
            data=json.loads(client.request.call_args.kwargs["body"])
            self.assertEqual(data,{k:packet[k] for k in ("model","input","text","reasoning")})
            self.assertEqual(list(data["text"]["format"]["schema"]["properties"]),["z","a"])
            client.close.assert_called_once()
            for payload in (b'{"object":"response.input_tokens","input_tokens":true}',
                            b'{"object":"response.input_tokens","input_tokens":1,"input_tokens":2}',
                            b'{"object":"response","input_tokens":5}', b'X'*4097):
                response.read.return_value=payload
                with self.assertRaises(engine.anchor_reader.ReaderError):
                    engine.count_input(packet)
            response.status=403
            with self.assertRaises(engine.anchor_reader.ReaderError):
                engine.count_input(packet)

    def test_streaming_rechecks_after_count_and_before_submission(self):
        auth=MagicMock(side_effect=[True,True,False])
        def offline(text,schema,*,model,reserve,max_output_tokens,stream_piece,**kw):
            data=engine.anchor_reader._request(model,text,schema,(),max_output_tokens,stream=True)
            self.assertFalse(reserve(model=model,image_count=0,body_bytes=len(data),
                                     max_output_tokens=max_output_tokens))
            raise engine.anchor_reader.ReaderError("unreserved")
        with patch.object(engine.local_counter,"count",return_value=80), \
             patch.object(engine.anchor_reader,"call",side_effect=offline), \
             self.assertRaisesRegex(engine.anchor_reader.ReaderError,"unreserved"):
            engine.infer("combined","written-breadth-1\n",{},1.75,auth,stream_piece=lambda _:None)

    def test_identical_visible_cards_cannot_rebind_evidence_or_related_claims(self):
        from comparative_selection import Revision
        from test_consolidated_plan import synthetic, fixtures
        stage = dict(id="amazon", cards=fixtures())
        data = synthetic()
        data["inventory"] = dict(claims=[], groups=[], links=[])

        def compile_trace(change):
            cursor = engine.open_stage(stage, [], self.manifest["owner"],
                lambda p,s: deepcopy(data), lambda: True, comparative=Revision.BREADTH)
            change(cursor._state)
            trace = engine._PlanTrace(data["plan"], cursor._state)
            wire = engine.compile_deck(cursor, stage["id"], "r", self.ticket, trace=trace)
            return wire, trace.hash.digest()

        original, binding = compile_trace(lambda _: None)
        for change in (lambda s: s.cards[0].update(id="new-origin"),
                       lambda s: s.queue[0].update(witness=2),
                       lambda s: next(c for c in s.claims if c["id"]==5).update(support=[1])):
            wire, changed = compile_trace(change)
            self.assertEqual(wire, original)
            self.assertNotEqual(changed, binding)

    def test_hidden_drift_on_unselected_terminal_path_blocks_finalization(self):
        from test_consolidated_plan import synthetic, fixtures
        self.manifest.update(selection="breadth-v1")
        self.manifest["stages"][0]["cards"] = fixtures()
        published = []
        changed = []
        advance = engine.advance

        def submit(src, prompt, schema, spent, authorize, *, stream_piece):
            raw = synthetic()
            result = dict(plan=raw["plan"], inventory=dict(claims=[], groups=[], links=[]),
                          annotations=raw["annotations"])
            stream_piece(json.dumps(result))
            self.assertEqual(len(published), 1)
            return dict(result=result, cost=.01)

        def drift(cursor, choice):
            result = advance(cursor, choice)
            state = result._state
            if published and [vote["answer"] for vote in state.history]==["favourite","skip"]:
                self.assertFalse(state.queue)
                self.assertEqual(state.status[5], "strengthened")
                state.status[5] = "weakened"
                changed.append(True)
            return result

        with patch.object(engine, "advance", new=drift), \
                self.assertRaisesRegex(ValueError, "Streamed interpretation changed"):
            engine.generate(self.manifest, [], "r", self.ticket, self.receipts.__getitem__,
                            self.receipts.__setitem__, lambda: True, submit=submit,
                            install=published.append)
        self.assertEqual(changed, [True])
        self.assertEqual(len(published), 1)
        self.assertEqual(self.receipts[0]["cost"], .01)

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
            checks=[]
            result,_=engine.generate(self.manifest,decisions,"r",self.ticket,
                self.receipts.__getitem__,self.receipts.__setitem__,lambda:checks.append(1) or True,
                submit=frozen,install=published.append)
            self.assertEqual(len(checks),4)  # start, submission, preview, final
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
