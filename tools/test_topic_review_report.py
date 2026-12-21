"""Synthetic topic report tests. No model or participant files."""
from base64 import b64encode
from codecs import BOM_UTF8
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase

from topic_review_report import generate


class TopicReviewReport(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "report.html"
        self.row = dict(rank=1, label="折り紙", reason="Saved two patterns", alternative="A gift",
                        event_count=1, ids=["E1", "E2"], sources=["saves"], raw="PRIVATE_RECORD")
        self.topic = dict(id=1, subject="Origami", status="inferred", strength="strong", valid=True,
                          value="low", reason="Several designs", rival="Gift wrapping",
                          why="Little uncertainty", refs=[1], members=[1], question="")

    def test_groups_citations_and_private_output(self):
        self.out.touch(mode=0o644)
        decisions = [dict(self.topic, members=[1, 2]),
                     dict(self.topic, id=2, status="ask", question="Do you fold paper?"),
                     dict(self.topic, id=3, status="hold", strength="weak"),
                     dict(self.topic, id=4, status="reject", valid=False, refs=[], strength="none")]
        rows = [dict(self.row, rank=2, label="PRIVATE_CANDIDATE", ids=["PRIVATE_ID"]), self.row]
        generate(self.out, decisions, rows, [dict(before="Paper", after="Folding", note="Narrowed")])
        page = self.out.read_text(encoding="utf-8-sig")
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.out.read_bytes().startswith(BOM_UTF8))
        for label in ("Inferred", "Ask", "On hold", "Rejected", "Comparison"):
            self.assertIn(f"<h2>{label} · 1</h2>", page)
        for text in ("All topics · 4", "Rank 1 · 折り紙", "saves · 1 known event", "<code>E2</code>",
                     "1 uncited candidate omitted", "No cited claims", "Do you fold paper?", "Narrowed"):
            self.assertIn(text, page)
        self.assertEqual(page.count("<details>"), 3)
        self.assertNotIn("<select", page)
        self.assertNotIn("PRIVATE_", page)

    def test_holds_distinguish_a_linked_detail_from_insufficient_evidence(self):
        detail = dict(self.topic, status="hold", tier="subordinate", family="Art",
                      parents=["Paper crafts", "Design"], links=["Crane patterns"],
                      eligibility="A narrower craft.", basis="Two saves in a single session.",
                      removal="Without the gift project there are no separate choices.",
                      dimensions=dict(specificity="high", independence="low", commitment="medium",
                                      persistence="unknown", diversity="low", rival="high"))
        weak = dict(self.topic, status="hold", tier="independent", id=2, subject="Bookbinding",
                    strength="weak", dimensions={"rival": "unknown"})
        descriptor = dict(self.topic, status="reject", tier="descriptor", id=3, subject="Blue",
                          strength="none", valid=False, refs=[])
        generate(self.out, [detail, weak, descriptor],
                 [dict(self.row, kind="interest", confidence="tentative")], [])
        page = self.out.read_text(encoding="utf-8-sig")
        for text in ("On hold · 2", "Subordinate · Kept internally under a broader topic",
                     "Independent · Needs more evidence", "Family</b> Art",
                     "Broader topics</b> Paper crafts, Design", "Related details</b> Crane patterns",
                     detail["eligibility"], detail["basis"], detail["removal"],
                     "Specificity</dt><dd>high", "Independence</dt><dd>low", "Commitment</dt><dd>medium",
                     "Persistence</dt><dd>unknown", "Diversity</dt><dd>low", "Rival explanation</dt><dd>unknown",
                     "1 known event · interest · tentative", '<select aria-label="Filter by tier">'):
            self.assertIn(text, page)
        self.assertEqual(page.count("high · weakens support"), 1)
        self.assertEqual(page.count("Needs more evidence"), 1)
        for tier in ("independent", "subordinate", "descriptor"):
            self.assertIn(f'<option value="{tier}">{tier.title()}</option>', page)
        self.assertNotIn("PRIVATE_", page)

    def test_comparison_navigation_and_optional_fields_are_inert(self):
        attack = '<img src="x">&'
        topic = dict(self.topic, family=attack, links=[attack], parents=[attack], eligibility=attack,
                     basis=attack, removal=attack)
        changes = [dict(before=attack, after=attack, note=attack),
                   dict(before="Folding", after="Origami", note="More specific")]
        generate(self.out, [topic], [self.row], changes)
        page = self.out.read_text(encoding="utf-8-sig")
        self.assertNotIn("<img", page)
        self.assertEqual(page.count("&lt;img src=&quot;x&quot;&gt;&amp;"), 10)
        self.assertIn('<nav aria-label="Comparison">', page)
        self.assertIn('<a href="#change-2">2 · Folding</a>', page)
        self.assertIn('<article id="change-2">', page)
        self.assertIn("More specific", page)

    def test_untrusted_text_and_offline_policy(self):
        attack = '</script><img src="x">&'
        generate(self.out, [dict(self.topic, subject=attack)], [dict(self.row, sources=[attack])],
                 [dict(before=attack, after="", note="")])
        page = self.out.read_text(encoding="utf-8-sig")
        self.assertNotIn("<img", page)
        self.assertEqual(page.count("&lt;img src=&quot;x&quot;&gt;&amp;"), 3)
        self.assertIn("default-src 'none'", page)
        for tag in ("style", "script"):
            content, = re.findall(f"<{tag}>(.*?)</{tag}>", page, re.S)
            digest = b64encode(sha256(content.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{digest}'", page)

    def test_actions_and_parent_gate(self):
        counts = dict(records=2,events=1,first="2025-01-05",last="2025-01-05",actions={"Saved":2})
        topic = dict(self.topic,status="ask",question="Are you interested in origami?",
                     gate="Are you interested in crafts?",counts=counts)
        generate(self.out,[topic],[self.row],[])
        page = self.out.read_text(encoding="utf-8-sig")
        for term in ("Saved × 2","1 event ID","2 distinct records","crafts?"):
            self.assertIn(term,page)

    def test_invalid_decisions_fail_before_writing(self):
        for bad in (dict(refs=[2]), dict(members=[]), dict(refs=[True]), dict(refs=[1, 1]),
                    dict(status="ask"), dict(status="invented"), dict(id="1"),
                    dict(tier="other"), dict(links="missing list"), dict(parents=[1]),
                    dict(dimensions={"rival": "weak"}), dict(dimensions={"extra": "high"}),
                    dict(dimensions=[]), dict(removal=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                generate(self.out, [dict(self.topic, **bad)], [self.row], [])
        with self.assertRaises(ValueError):
            generate(self.out, [self.topic], [self.row, self.row], [])
        self.assertFalse(self.out.exists())
