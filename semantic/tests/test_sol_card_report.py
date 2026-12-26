"""Private question previews rendered from synthetic claims and evidence."""
from unittest import TestCase

from written_ontology.sol_report import render


class CardReport(TestCase):
    def setUp(self):
        records = [
            dict(id=eid, source="calendar", action="Booking", context="Studio class",
                 date="2026-01-05", event="one")
            for eid in ["E1", 'E2"><img src=x>']
        ]
        claims = [
            dict(id=cid, label="Ceramics", kind="experience", confidence="tentative",
                 reason="Class booking", event_count=1, score=42, ids=[row["id"]])
            for cid, row in zip(["C1", "C2&"], records)
        ]
        first = dict(id="A", question="Did you take a studio class?", claim_ids=["C1"],
                     evidence_ids=["E1"], answers=[True, False])
        second = dict(id="B", question="Did you visit <Studio & Co>?", claim_ids=["C2&", "C1"],
                      evidence_ids=[records[1]["id"], "E1"], answers=[True, False])
        self.report = dict(claims=claims, evidence=records, coverage={}, fingerprint="synthetic",
                           questions=[second, first])

    def test_ordered_questions_link_to_current_claims_and_exact_evidence(self):
        page = render(self.report)
        self.assertIn('href="#questions"', page)
        self.assertNotIn("Private profile draft", page)
        section = page.split('<section id="questions"', 1)[1].split("</section>", 1)[0]
        self.assertIn("True or False", section)
        self.assertIn("Preview questions (2)", section)
        self.assertLess(section.index("Did you visit"), section.index("Did you take"))
        self.assertIn("&lt;Studio &amp; Co&gt;", section)
        self.assertNotIn("<img src=x>", page)
        self.assertIn('href="#claim-1">C2&amp;</a>', section)
        self.assertIn('href="#record-1">E2&quot;&gt;&lt;img src=x&gt;</a>', section)
        for target in ("claim-0", "claim-1", "record-0", "record-1"):
            self.assertIn(f'href="#{target}"', section)
            self.assertEqual(page.count(f'id="{target}"'), 1)
        self.assertNotIn("<button", section)

    def test_empty_questions_keep_full_inventory(self):
        page = render(dict(self.report, questions=[]))
        self.assertIn("no factual questions", page)
        self.assertIn("Browse 2 evidence records", page)
        self.assertNotIn('<p class="context"></p>', page)

    def test_unrelated_evidence_and_unknown_claim_rejected(self):
        for values in (dict(claim_ids=["missing"]), dict(evidence_ids=['E2"><img src=x>'])):
            with self.subTest(values=values), self.assertRaises(ValueError):
                render(dict(self.report, questions=[dict(self.report["questions"][1], **values)]))

    def test_legacy_summary_and_claim_shortcuts(self):
        report = self.report.copy()
        del report["questions"]
        page = render(dict(report, summary="A <studio> class.", summary_ids=["C1"]))
        self.assertIn("Private profile draft", page)
        self.assertIn("A &lt;studio&gt; class.", page)
        self.assertIn('href="#claim-0">C1</a>', page)
        self.assertNotIn('id="questions"', page)
        self.assertNotIn("revealLinkedRecord", page)

    def test_terms_preserve_scoped_actions_evidence_and_original_anchors(self):
        third = dict(self.report["claims"][1], id="C3", label="Same name", reason="Separate work")
        watched = dict(self.report["claims"][0], label="Aster & Moss", ontology={"action": "watched"})
        read = dict(self.report["claims"][1], label="Aster in Winter", ontology={"action": "read"},
                    reason="Reading log", confidence="supported",
                    grouped_signals=[dict(label="Library note", confidence="tentative",
                                          ids=self.report["claims"][1]["ids"])])
        terms = [dict(term_id="work-1", term_label=watched["label"], claim_ids=["C2&", "C1"]),
                 dict(term_id=None, term_label="Same name", claim_ids=["C3"])]
        page = render(dict(self.report, claims=[watched, third, read], terms=terms))
        self.assertEqual(page.count('<section class="term-group"'), 1)
        group = page.split('<section class="term-group"', 1)[1].split("</section>", 1)[0]
        self.assertIn('<h3 id="term-0">Aster &amp; Moss</h3>', group)
        self.assertEqual(group.count("Aster &amp; Moss"), 1)
        first, second = group.split('id="claim-0"', 1)
        self.assertIn('id="claim-2"', first)
        self.assertIn("<h4>Read · Aster in Winter</h4>", first)
        self.assertIn("Reading log", first)
        self.assertIn("Library note", first)
        self.assertIn('E2&quot;&gt;&lt;img src=x&gt;', first)
        self.assertNotIn("<dd>E1</dd>", first)
        self.assertIn("<h4>Watched</h4>", second)
        self.assertIn("<dd>E1</dd>", second)
        self.assertNotIn("Reading log", second)
        self.assertNotIn("Same name", group)
        for index in range(3):
            self.assertEqual(page.count(f'id="claim-{index}"'), 1)
        self.assertIn('href="#claim-2">C2&amp;</a>', page)
        self.assertIn('<h3>Same name</h3>', page)

    def test_term_index_rejects_missing_duplicate_or_unknown_claims(self):
        term = dict(term_id="work-1", term_label="Title", claim_ids=["C1", "C2&"])
        for terms in ([], [dict(term, claim_ids=["C1"])], [term, term],
                      [dict(term, claim_ids=["C1", "C1"])], [dict(term, claim_ids=["missing"])],
                      [dict(term, term_id=None)], [dict(term, term_label="")],
                      [dict(term, claim_ids=["C1"]), dict(term, claim_ids=["C2&"])]):
            with self.subTest(terms=terms), self.assertRaises(ValueError):
                render(dict(self.report, terms=terms))
