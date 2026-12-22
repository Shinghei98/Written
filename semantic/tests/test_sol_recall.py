"""Synthetic data only. These tests exercise the recall and attribution contract."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from written_ontology.sol_recall import assess, stats, source_index, sha, document, family
from written_ontology.sol_standalone import ranking


def card(i, source="photos", event="outing-1"):
    return dict(id=i,source=source,action="Camera capture",context="Glazing a ceramic bowl",event=event,date="2025-05-06")


def proposal(*ids, kind="interest", label="Pottery", confidence="supported"):
    return dict(label=label,kind=kind,confidence=confidence,ids=list(ids),
                reason="The scene is a ceramics studio.")


class RecallChecks(TestCase):
    def setUp(self):
        self.idx={c["id"]:c for c in (card("P1"),card("P2"),card("Z","amazon","order"))}
        self.pool={"first":proposal("P1"),"second":proposal("P2",label="Ceramics"),
                   "single":proposal("Z",kind="experience",label="Ordered glaze",confidence="tentative")}

    def test_claim_requires_exact_batch_membership(self):
        with self.assertRaises(ValueError): assess([proposal("Z")],{"P1":self.idx["P1"]})
        with self.assertRaises(ValueError): assess([proposal("P1","P1")],self.idx)
        self.assertEqual(len(assess(list(self.pool.values()),self.idx)),3)

    def test_one_outing_does_not_double_count_frames(self):
        pool = {"first":proposal("P1","P2"), "single":self.pool["single"]}
        self.assertEqual(stats(self.idx,pool)["cited"],3)
        result = ranking(self.idx,pool,"2026-01-01")
        merged = next(r for r in result if r["draft_key"]=="first")
        self.assertEqual(merged["event_count"],1)
        self.assertEqual(merged["score"],ranking(self.idx,{"first":self.pool["first"]},"2026-01-01")[0]["score"])
        self.assertIn("single",{r["draft_key"] for r in result})

    def test_rank_does_not_remove_weaker_candidates(self):
        many={str(i):proposal("P1",label=f"Repeated item {i}")for i in range(100)}
        many["rare"]=self.pool["single"]
        rows=ranking(self.idx,many,"2025-05-06")
        self.assertEqual(len(rows),101)
        self.assertEqual([r["draft_key"] for r in rows], list(many))
        first = ranking(self.idx, dict(rare=self.pool["single"], repeated=proposal("P1","Z")), "2025-05-06")
        self.assertLess(first[0]["score"], first[1]["score"])
        self.assertEqual([(r["id"],r["draft_key"]) for r in first], [("C001","rare"),("C002","repeated")])

    def test_families_normalize_mirrors(self):
        self.assertEqual(family("google_calendar"),family("outlook_calendar"))
        self.assertEqual(family("music_library"),family("apple_music"))
        self.assertEqual(family("photos"),family("profile_photos"))
        self.assertNotEqual(family("photos"),family("youtube"))

    def test_caption_or_private_answers_never_become_fresh_input(self):
        for c in (dict(card("P1"),photo=True),card("P1","user")):
            with TemporaryDirectory() as d:
                p=Path(d)
                document(p/"evidence.json",[c])
                document(p/"proof.json",{"cards":sha(p/"evidence.json"),"inputs":{}})
                with self.assertRaises(ValueError):source_index(p)


    def test_tracking_distinguishes_unused_rejected_and_grouped(self):
        from written_ontology.sol_recall_report import evidence_flow
        report=dict(evidence=[*self.idx.values(),card("U")],
                    claims=[dict(id="C001",ids=["P1","P2"])])
        # Historical audit files remain readable even though new runs have no editor.
        trace={k:dict(original=c, stage="discovery", verified=c) for k,c in self.pool.items()}
        trace["single"]=dict(original=self.pool["single"],stage="revisit")
        flow=evidence_flow(report,dict(trace=trace))
        self.assertEqual(flow["U"]["state"],"Never cited")
        self.assertEqual(flow["Z"]["state"],"Lost at first review")
        self.assertEqual(flow["P2"]["reader"],["second"])
        self.assertEqual(flow["P2"]["final"],["C001"])

    def test_grades_cannot_count_tentative_only_as_matched(self):
        from written_ontology.sol_recall_report import verify_grades
        row=dict(ref_id="r",status="Matched",explanation="Ambiguous",claim_ids=["single"])
        for wrong in [row,dict(row,claim_ids=["unseen"]),dict(row,claim_ids=[])]:
            with self.assertRaises(ValueError):verify_grades([wrong],[dict(id="r")],self.pool)
        verify_grades([dict(row,status="Tentative")],[dict(id="r")],self.pool)

    def test_tamper_after_sealing(self):
        from written_ontology.sol_recall_report import checked
        with TemporaryDirectory() as d:
            p=Path(d)
            for f in ["predictions","audit","claim-list"]:
                document(p/(f+".json"),{})
            digest=sha(p/"audit.json")
            document(p/"freeze.json",dict(prediction_sha256=digest,audit_sha256=digest,claim_list_sha256=digest))
            self.assertIn("audit_sha256",checked(p))
            (p/"audit.json").chmod(0o600)
            (p/"audit.json").write_text("[]")
            with self.assertRaises(ValueError):checked(p)

    def test_only_one_global_response_can_cite_resolved_rows(self):
        from written_ontology.sol_recall import _investigated
        receipt = dict(request="a"*64, response="b"*64, claims=[proposal("P1")])
        idx = dict(self.idx, P2=dict(self.idx["P2"], photo=True, context="unresolved", extraction={"model":"test"}))
        self.assertEqual(_investigated(receipt, idx), {"fusion-001":proposal("P1")})
        for invalid in (receipt["claims"], dict(receipt, keep=["old-lead"]),
                        dict(receipt, request=""), dict(receipt, claims=[proposal("P2")]),
                        dict(receipt, claims=[proposal("P1","unseen")])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _investigated(invalid, idx)
