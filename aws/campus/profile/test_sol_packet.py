"""Network-free checks of the student input representation."""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / directory) for directory in ("aws/private_sol", "aws/experiments/nova")]

import sol_packet
from portfolio_review import encode


class StudentPacket(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        # Clean CI checkouts do not include the offline release vocabulary.
        self.enterContext(patch.object(sol_packet.local_counter, "count", new=len))
        self.packet = dict(records=dict(evidence=[], by_field=[]), source_leads=[], testimony=[])

    def test_format_choice_follows_token_cost_and_keeps_original_on_tie(self):
        rows = [[n, "shared", "shared", None, "content", None] for n in range(32)]
        self.packet["records"]["evidence"] = rows
        for cost in (3, 4, 5):
            with patch.object(sol_packet.local_counter, "count", side_effect=[cost, 4]):
                result = sol_packet.pack(self.packet, joint=False)
                self.assertEqual("evidence_runs" in result["records"], cost < 4)
                self.assertEqual(self.packet, sol_packet.unpack(result))

    def roundtrip(self, joint=False):
        original = deepcopy(self.packet)
        packed = sol_packet.pack(self.packet, joint=joint)
        restored = sol_packet.unpack(json.loads(encode(packed)))
        self.assertEqual(encode(original), encode(restored))
        self.assertEqual(original, self.packet)
        self.assertEqual(packed, sol_packet.pack(restored, joint=joint))
        return packed

    def test_only_consecutive_common_headers_share_fields(self):
        ledger = self.packet["records"]
        ledger["music"] = dict(tables=[dict(rows=[[23, "能楽"]])])
        ledger["by_field"] = [["credit", "Arts", [71, 90]]]
        for source, action, date in [
                ("first", "saved", None), ("second", "saved", None), ("first", "saved", None),
                ("first", "saved", "2030"), ("first", "played", "2030")]:
            for i in range(7):
                number = 999 - len(ledger["evidence"])
                content = "能楽 · 天文" if i % 2 else {"text": "a\n|@4", "n": 0}
                ledger["evidence"].append([number, source, action, date, content, i or None])
        out = self.roundtrip()["records"]
        self.assertEqual(len(out["evidence_runs"]), 5)
        self.assertEqual(out["evidence_runs"][0][-1][:2],
                         [[999, {"text": "a\n|@4", "n": 0}], [998, "能楽 · 天文", 1]])
        self.assertEqual(out["music"], ledger["music"])
        self.assertEqual(out["by_field"], ledger["by_field"])

    def test_lead_scopes_keep_positional_defaults_and_independent_citations(self):
        for status in ("tentative", "confirmed", "tentative"):
            for against, answers, scope in product(([], [4]), ([], [6]), ("", "specific")):
                self.packet["source_leads"].append(
                    ["web", "text", "concept", "interest", status, [8, 5], against, answers, scope])
        groups = self.roundtrip(joint=True)["lead_runs"]
        self.assertEqual(len(groups), 3)
        items = groups[0][-1]
        self.assertEqual(items[0], ["text", [8, 5]])
        self.assertEqual(items[1], ["text", [8, 5], [], [], "specific"])
        self.assertEqual(items[2], ["text", [8, 5], [], [6]])
        self.assertEqual(items[4], ["text", [8, 5], [4]])

    def test_answer_shapes_and_prior_source_summary(self):
        answer = dict(id=3, subject="baking", form="activity", relation="habit",
                      question="Do you still bake?", answer="no", support=[10])
        self.packet["source_leads"] = [dict(source="text", actions={}, claims=[], observations=[])]
        self.packet["earlier_answers"] = [dict(answer, source="text", id=-7, support=[])]
        out = self.roundtrip()
        self.assertEqual(out["source_leads"], self.packet["source_leads"])
        self.assertEqual(out["earlier_rows"][0], [-7, "text", "Do you still bake?", "no",
                                                  "baking", "activity", "habit", []])
        del self.packet["earlier_answers"]
        self.packet.update(testimony=[answer], source_leads=[])
        self.assertEqual(self.roundtrip(joint=True)["testimony_rows"][0],
                         [3, "Do you still bake?", "no", "baking", "activity", "habit", [10]])

    def test_keep_unknown_answer_fields_and_singleton(self):
        self.packet["records"]["evidence"] = [[6, "s", "a", None, "text", 11]]
        self.packet["testimony"] = [dict(id=1, form="new", extra=[], subject="unchanged")]
        self.assertEqual(self.packet, self.roundtrip(joint=True))

    def test_ambiguous_or_misaligned_input_is_rejected(self):
        for extra in (dict(lead_runs=[]), dict(testimony_rows=[]), dict(earlier_rows=[])):
            with self.assertRaises(ValueError):
                sol_packet.pack(dict(self.packet, **extra), joint=False)
        with self.assertRaises(ValueError):
            sol_packet.unpack(dict(self.packet, records=dict(evidence=[], evidence_runs=[])))
        with self.assertRaises(ValueError):
            sol_packet.unpack(dict(self.packet, earlier_rows=[[1, "missing columns"]]))
        with self.assertRaises(ValueError):
            sol_packet.unpack(dict(records={}, lead_runs=[["s", "f", "r", "a", [[1] * 6]]]))

    def test_roundtrip_check_rejects_silent_loss(self):
        self.packet["records"]["evidence"] = [[i, "web", "saved", None, "x", None] for i in range(8)]
        with patch.object(sol_packet, "_evidence_runs", return_value=[]):
            with self.assertRaisesRegex(ValueError, "changed during compression"):
                self.roundtrip()
