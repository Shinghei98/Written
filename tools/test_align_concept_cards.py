from unittest import TestCase

import align_concept_cards as delta


class Alignment(TestCase):
    def test_comparison_never_infers_identity_from_shared_citations(self):
        def q(i,label):
            return dict(id=i,question=label,reason="Private explanation",evidence_ids=["r1"],swipe="PRIVATE")
        before=dict(questions=[q(1,"Do you like tea?"),q(2,"Do you like green tea?"),
                               q(3,"Do you like ceramics?"),q(4,"Do you like cats?")])
        after=dict(questions=[q(5,"Do you like tea?"),q(6,"Do you like cycling?")],
                   claims=[dict(id=1,label="Ceramics",kind="interest",confidence="tentative",
                                reason="PRIVATE",ids=["r1"],source_count=1,event_count=1)])
        report=delta.align(before,after,None)
        self.assertEqual(report["fresh"][0]["prior"],"1")
        rows=delta.as_card_rows(report,before["questions"],after["questions"])
        self.assertEqual([r["status"] for r in rows],["same","previous","previous","previous","new"])
        after["questions"][0]["question"]="Changed"
        with self.assertRaises(ValueError):
            delta.as_card_rows(report,before["questions"],after["questions"])
