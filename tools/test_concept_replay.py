"""Invented evidence only. No account, prior answers, network or local model."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import concept_replay as cr


def evidence(key,source="photos"):
    return dict(id=key,source=source,action="Saved image" if source=="photos" else "Ordered",
                context="An introduction to raised beds for herbs",event="outing",date="2025-06")


def concept(*ids):
    return dict(label="herb gardening",kind="interest",confidence="tentative",ids=list(ids),
                reason="Saved instructions for starting an herb garden.",
                motive="Growing herbs",alternative="Gift planning")


class Reconstruction(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dest=Path(folder.name)
        self.cards=[evidence("a"),evidence("b","amazon")]

    def test_projection_never_sends_labels_swipes_or_coordinates(self):
        card=dict(self.cards[0],answers=["PRIVATE"],feedback="PRIVATE",intent="PRIVATE",
                  scan=dict(ocr=["Home gardening"],metadata={"latitude":"PRIVATE","created":"2025"}))
        rows=cr.observations([card])
        self.assertNotIn("PRIVATE",json.dumps(rows))
        self.assertEqual(rows[0][-1],["Home gardening"])
        self.assertEqual(cr.observations(self.cards)[0][5],cr.observations(self.cards)[1][5])

    def test_excluded_witness_removes_mixed_bindings(self):
        rows = [evidence(key) for key in ("a", "b", "c")]
        data = dict(evidence=rows, claims=[dict(id="x", ids=["a", "b"]), dict(id="y", ids=["c"])],
                    questions=[dict(id=k, claim_ids=[k], evidence_ids=[ref])
                               for k, ref in (("x","a"), ("y","c"))])
        clean = cr.eligible_view(data, {"b"})
        self.assertEqual([q["id"] for q in clean["questions"]], ["y"])
        self.assertEqual([c["id"] for c in clean["claims"]], ["y"])
        self.assertEqual([e["id"] for e in clean["evidence"]], ["a", "c"])
        with self.assertRaises(ValueError):
            cr.eligible_view(data, {"missing"})

    def test_retired_preview_preserves_wording_without_borrowing_evidence(self):
        cr.write(self.dest/"sealed"/"predictions.json",dict(claims=[],questions=[]))
        cr.write(self.dest/"reviewed-deck.json",dict(questions=[]))
        text="Have you ever visited Oslo?"
        path=self.dest/"delivered.json"
        cr.write(path,[dict(question_id=cr.question_id(text),question=text,response="PRIVATE")])
        item,=cr.baseline(self.dest,path)["questions"]
        self.assertEqual(item["question"],text)
        self.assertEqual(item["evidence_ids"],[])
        self.assertNotIn("PRIVATE",json.dumps(item))
        cr.write(path,[dict(question_id=cr.question_id(text),question="Do you like Oslo?")])
        with self.assertRaises(ValueError):
            cr.baseline(self.dest,path)
