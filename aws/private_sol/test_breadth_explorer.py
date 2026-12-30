"""Checks for the offline comparison viewer, using generated responses only."""
from copy import deepcopy
import json
import re
from unittest import TestCase
from unittest.mock import patch

import breadth_explorer as explorer
from test_breadth_export import sample


class Explorer(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))

    def test_cards_claims_and_untrusted_strings(self):
        stage = sample()
        stage["name"] = "</script><script>bad()</script>"
        before = deepcopy(stage)
        data = explorer.stage_view(stage)
        self.assertEqual(stage,before)
        self.assertEqual(sum(data["types"].values()),data["retained"])
        self.assertEqual(len(data["entries"]),len(stage["claims"]))
        self.assertEqual(len(data["cards"]),4)
        self.assertEqual({len(c["choices"]) for c in data["cards"].values()},{4})
        page = explorer.render(data)
        self.assertNotIn(stage["name"],page)
        self.assertIn("default-src 'none'",page)
        self.assertNotIn("innerHTML",page)
        embedded, = re.findall(r'<script id="data" type="application/json">(.*?)</script>',page)
        self.assertEqual(json.loads(embedded),data)

    def test_reject_inconsistent_inventory_or_route(self):
        stage=sample()
        with self.assertRaises(ValueError):
            explorer.stage_view(dict(stage,retained=0))
        stage["wire"]["nodes"][0]["next"]["skip"]=10000
        with self.assertRaises(ValueError):
            explorer.stage_view(stage)
