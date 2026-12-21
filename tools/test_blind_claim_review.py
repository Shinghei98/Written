"""Synthetic tests for the isolated claim review. No model calls or private data."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import blind_claim_review as b
import review_claim_deck as cli
from written_ontology.question_concepts import question_id


class BlindReview(TestCase):
    def setUp(self):
        self.cards, questions, evidence = [], [], []
        for i,label in enumerate(["ceramics","pottery","porcelain","documents","trail walks"],1):
            text=f"Do you like {label}?"
            ref=question_id(text)
            self.cards.append(dict(question_id=ref,number=i,question=text,decision="PRIVATE",
                                   response="PRIVATE",notes="PRIVATE",concept_key="PRIVATE"))
            questions.append(dict(id=ref, question=text, evidence_ids=[str(i)], reason="PRIVATE"))
            evidence.append(dict(id=str(i), event="PRIVATE", source="photos",
                                 context="PRIVATE" if i in (1,4) else "Handmade cups",
                                 action="Unverified AI interpretation" if i==4 else "Saved"))
        self.report=dict(questions=questions,evidence=evidence)
        self.reviewed=dict(questions=[])
        self.data=b.packet(self.cards,self.report,self.reviewed,start=2,end=5)
        self.a=[[2,"Merge","Do you like ceramics?",1,"Equivalent wording.",0],
                [3,"Keep","",None,"An independent craft.",0],
                [4,"Remove","",None,"An incidental object.",2],
                [5,"Reword","Do you like walking on trails?",None,"Use a direct verb.",1]]
        self.other=deepcopy(self.a)
        self.other[2]=[4,"Keep","",None,"Strong collecting clue.",1]
        self.other[3]=[5,"Keep","",None,"Already clear.",2]

    def test_allowlist_and_unknown_event(self):
        self.assertNotIn("PRIVATE",json.dumps(self.data))
        self.assertEqual(self.data["earlier"], [[1,self.cards[0]["question"]]])
        self.assertEqual(self.data["candidates"][0]["evidence"][0][2],1)
        self.report["evidence"][1]["event"]=None
        data=b.packet(self.cards,self.report,self.reviewed,start=2,end=5)
        self.assertIsNone(data["candidates"][0]["evidence"][0][2])
        self.reviewed["excluded_evidence_ids"]=["2"]
        with self.assertRaises(ValueError):
            b.packet(self.cards,self.report,self.reviewed,start=2,end=5)

    def test_disagreement_prioritizes_presence_without_changing_primary(self):
        rows=b.compare(self.data,self.a,self.other,count=2)
        self.assertEqual([x["review"] for x in rows],[None,None,1,2])
        self.assertEqual([x["decision"] for x in rows],[r[1] for r in self.a])
        self.assertEqual(b.compare(self.data,self.a[::-1],self.other,count=2),rows)

    def test_missing_repeated_unbound_and_circular_targets(self):
        cases=[self.a[1:],self.a+[self.a[0]]]
        for target in (2,4,0,6):
            bad=deepcopy(self.a)
            bad[0][3]=target
            cases.append(bad)
        cases.append([[2,"Merge","Do you like porcelain?",3,"Other material.",0],
                      [3,"Merge","Do you like pottery?",2,"Other material.",0]]+self.a[2:])
        for rows in cases:
            with self.assertRaises(ValueError):
                b.validate(self.data,rows)

    def test_frozen_replay_rejects_changed_input_and_overwrite(self):
        with TemporaryDirectory() as parent:
            dest=Path(parent)/"test"
            cli.freeze(dest,self.cards,self.report,self.reviewed,2,5,2)
            cli.write(dest/"A/decisions.json",self.a)
            cli.write(dest/"B/decisions.json",self.other)
            self.assertEqual(cli.reconcile(dest)["review"],2)
            snapshot=(dest/"results.json").read_bytes()
            labels={self.cards[0]["question_id"]:"Shouldn’t be a card"}
            self.assertEqual([r["number"] for r in cli.audit_targets(dest,labels)],[2])
            self.assertEqual((dest/"results.json").read_bytes(),snapshot)
            with self.assertRaises(FileExistsError):
                cli.reconcile(dest)
            (dest/"B/input.json").write_text("{}")
            with self.assertRaises(ValueError):
                cli.reconcile(dest)
