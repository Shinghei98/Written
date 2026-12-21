"""Synthetic card comparisons only. No network, models or data files."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import re
from unittest import TestCase

from card_wording_report import report, comparison


def card(status, before="", after="", *, risk=False, evidence=(), reason=""):
    return dict(status=status, before=before, after=after, risk=risk,
                evidence=list(evidence), reason=reason)


def render(*rows, before=0, after=0, answered=0):
    return report(dict(counts=dict(before=before, after=after, answered=answered), rows=list(rows)))


class CardWordingReport(TestCase):
    def test_comparison_respects_exclusions_and_answered_cards(self):
        source = dict(questions=[dict(id=k, question=k, evidence_ids=["x"]) for k in "abcd"],
                      evidence=[dict(id="x", context="private")])
        deck = dict(excluded_evidence_ids=["x"], questions=[dict(id="w", question="W", originals=["a","b"])],
                    decisions={k:dict(why="Review",target="w" if k in "ab" else None,risk=False) for k in "abcd"})
        diff = comparison(source, deck, {"d"})
        self.assertEqual(diff["counts"], dict(before=3,after=1,answered=1))
        self.assertEqual([r["status"] for r in diff["rows"]], ["merged","merged","removed"])
        self.assertTrue(all(not row["evidence"] for row in diff["rows"]))
        with_answers = comparison(source, deck, {"d"}, include_answered=True)
        self.assertEqual(with_answers["counts"], diff["counts"])
        self.assertEqual(with_answers["rows"][-1]["status"], "answered")

    def test_totals_and_filters_keep_each_input_in_a_merge(self):
        page = render(
            card("removed", "A", reason="Unsupported"),
            card("merged", "B", "Pair", risk=True, reason="Check narrow detail"),
            card("merged", "C", "Pair"),
            card("reworded", "D", "Revision"),
            card("unchanged", "E", "E"),
            card("added", after="F"),
            card("answered", "G"),
            before=6, after=4, answered=1,
        )
        for label, total in (("Before", 6), ("After", 4), ("Answered", 1)):
            self.assertIn(f"<dt>{label}</dt><dd>{total}</dd>", page)
        self.assertEqual(page.count("<article "), 7)
        self.assertEqual(page.count(">Pair</p>"), 2)
        self.assertIn("Check narrow detail", page)
        self.assertIn("Specific interest at risk (1)", page)
        self.assertIn('<article data-status="merged" data-risk="1">', page)
        self.assertIn('type="search"', page)
        for status in ("removed", "merged", "reworded", "unchanged", "added", "answered"):
            count = 2 if status == "merged" else 1
            self.assertEqual(page.count(f'<article data-status="{status}"'), count)
            self.assertIn(f'data-filter="{status}"', page)
            self.assertIn(f'{status.title()} <b>{count}</b>', page)

    def test_evidence_links_stay_with_their_card_and_action(self):
        first = dict(id="E1", source="Mock", action="Saved", context="金継ぎ")
        second = dict(id="E2", source="Sample", action="Viewed", context="🌱")
        page = render(card("removed", "A", evidence=[first, second]),
                      card("removed", "B", evidence=[first]), before=2)
        links = []
        for entry in page.split("<article ")[1:]:
            urls = re.findall(r'href="([^"]+)"', entry)
            self.assertEqual(urls, ["#" + key for key in re.findall(r'<li id="([^"]+)"', entry)])
            links.extend(urls)
        self.assertEqual(len(set(links)), 3)
        self.assertEqual(page.count("Mock · Saved"), 2)
        self.assertEqual(page.count("金継ぎ"), 2)
        self.assertIn("Sample · Viewed", page)
        self.assertIn("🌱", page)

    def test_untrusted_fields_stay_plain_text_and_no_unlisted_data_leaks(self):
        payload = '</script><img src="https://invalid.example"><a onclick=bad>&'
        record = dict(id=payload, source=payload, action=payload, context=payload,
                      private_key="NEVER_RENDER")
        item = card("reworded", payload, payload, evidence=[record], reason=payload)
        page = render(item, before=1, after=1)
        self.assertNotIn("NEVER_RENDER", page)
        self.assertNotIn("<img", page)
        self.assertNotIn("<a onclick", page)
        self.assertEqual(page.count(escape(payload)), 8)
        self.assertEqual(re.findall('href="([^"]*)"', page), ["#ev-1-1"])
        self.assertIn("default-src 'none'", page)
        script, = re.findall(r"<script>(.*?)</script>", page, re.S)
        digest = b64encode(sha256(script.encode()).digest()).decode()
        self.assertIn(f"script-src 'sha256-{digest}'", page)
        with self.assertRaises(ValueError):
            render(card(payload))

    def test_empty_inventory_and_missing_evidence_are_visible(self):
        self.assertIn('id="result">0 rows', render())
        self.assertIn("No evidence linked", render(card("answered", "A"), before=1, answered=1))
