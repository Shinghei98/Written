"""Paid-call guard and audit checks on synthetic records only."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import compare_run as run
from compare_report import inspect_deck, InvalidReport


class ComparisonGuards(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(run, "OUT", folder))
        self.api = self.enterContext(patch.object(run.anchor_reader, "call", side_effect=self.fake))
        self.failed = False

    def fake(self, prompt, schema, *, reserve, model, max_output_tokens, **kwargs):
        self.assertTrue(reserve(model=model, image_count=0, body_bytes=200, max_output_tokens=max_output_tokens))
        self.assertTrue((run.OUT/"hold-0.json").is_file())
        if self.failed:
            raise TimeoutError
        return dict(options=[], note="Unclear"), dict(input_tokens=100, output_tokens=50)

    def request(self, stamp="identical", binding="original", spent=0):
        return run.attempt(0, "synthetic", "prompt", {}, stamp, binding, spent, lambda: True)

    def test_restart_reuses_only_the_same_request_and_approved_records(self):
        receipt, replay = self.request()
        self.assertFalse(replay)
        self.assertEqual(self.request(), (receipt, True))
        for changed in [dict(stamp="changed"), dict(binding="changed")]:
            with self.assertRaises(ValueError):
                self.request(**changed)
        self.api.assert_called_once()

    def test_timeout_after_reservation_never_submits_twice(self):
        self.failed = True
        with self.assertRaises(TimeoutError):
            self.request()
        with self.assertRaises(ValueError):
            self.request()
        self.api.assert_called_once()

    def test_cannot_reserve_past_the_ceiling(self):
        with self.assertRaises(ValueError):
            self.request(spent=run.CEILING)
        self.assertFalse(list(run.OUT.iterdir()))

    def test_replay_rejects_altered_result_or_cost(self):
        receipt, _ = self.request()
        self.assertEqual(run.checked(receipt,"synthetic","identical"), receipt["result"])
        for change in [dict(result={}), dict(cost=0), dict(source="other")]:
            with self.assertRaises(ValueError):
                run.checked({**receipt, **change}, "synthetic", "identical")

    def test_records_comparison_ignores_eligible_earlier_votes_and_keeps_fitness_isolated(self):
        packet = dict(records=[{"action":"Saved","context":"Sketchbook"}],
                      source_leads=[], testimony=[], earlier_answers=[])
        def obs(source):
            return run.evidence("Untrusted JSON data follows:\n\n"+json.dumps(packet),source)
        before = obs("synthetic")
        packet["earlier_answers"].append("no")
        self.assertEqual(before,obs("synthetic"))
        with self.assertRaises(ValueError):
            obs("health")
        packet["records"][0]["context"] = "Altimeter"
        self.assertNotEqual(before,obs("synthetic"))
        packet["records"][0]["source"] = "health"
        with self.assertRaises(ValueError):
            obs("combined")

    def test_comparison_rejects_missing_edges_and_unreachable_cards(self):
        node = dict(id=1, kind="extension", question="Did you try it?", why="A saved session.",
                    next=dict(yes=0, no=0, favourite=0, skip=0))
        wire = dict(source="synthetic", version=1, limit=3, root=1, nodes=[node])
        self.assertEqual(inspect_deck(wire)[-1],4)
        with self.assertRaises(InvalidReport):
            inspect_deck(dict(wire,root=0))
        node["next"]["skip"]=2
        with self.assertRaises(InvalidReport):
            inspect_deck(wire)
