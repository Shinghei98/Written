"""Input integrity and isolation for offline replay. All observations are invented."""

from datetime import date
import json
import unittest

from written_ontology.v1 import Packet, Proposition, Store
from written_ontology.v1.evaluation import Fact, compare, evaluate


TRIED = Proposition("weaving", "experience", "tried")


class EvaluationSafetyTests(unittest.TestCase):
    def fixture(self, *, owner="reader", context="Loom demonstration", synthetic=True):
        store = Store(synthetic=synthetic)
        self.addCleanup(store.db.close)
        store.register("weaving", "activity", "Weaving")
        packet = Packet(owner, "fixture", [
            dict(id=i, source="calendar", action="Booking recorded", event=i, context=text,
                 owner=owner, synthetic=synthetic, date="2030-01")
            for i, text in (("A", "Weaving class"), ("B", context))
        ], allowed_sources={"calendar"}, synthetic=synthetic)
        receipt = store.record(packet, TRIED, ["A"], reason="A class booking.",
                               question="Have you tried weaving?", value="Check participation.")
        return store, packet, receipt

    def replay(self, store, packet, *, version="A", as_of=date(2030, 5, 1),
               clues=("A",), response="true", eligible_packets=()):
        return evaluate(store, [packet], version=version, as_of=as_of,
                        reference={TRIED: Fact(True, clues)}, responses={TRIED: response},
                        eligible_packets=eligible_packets)

    def test_replay_leaves_no_presentations_predictions_or_feedback(self):
        store, packet, _ = self.fixture()
        before = list(store.db.iterdump())
        json.dumps(self.replay(store, packet), allow_nan=False)
        self.assertEqual(list(store.db.iterdump()), before)

    def test_comparison_requires_identical_inputs_including_uncited_context(self):
        store, packet, _ = self.fixture()
        baseline = self.replay(store, packet)
        compare(baseline, self.replay(store, packet, version="B"))
        for inputs, changes in [
            ({"owner": "other"}, {}),
            ({"context": "Loom repair"}, {}),
            ({}, {"as_of": date(2030, 5, 2)}),
            ({}, {"clues": ("A", "B")}),
            ({}, {"response": "skip"}),
        ]:
            with self.subTest(inputs=inputs, changes=changes):
                other, new_packet, _ = self.fixture(**inputs)
                candidate = self.replay(other, new_packet, version="B", **changes)
                with self.assertRaises(ValueError):
                    compare(baseline, candidate)

    def test_rejects_unknown_clues_and_existing_answers(self):
        store, packet, receipt = self.fixture()
        with self.assertRaises(ValueError):
            self.replay(store, packet, clues=("A", "missing"))
        store.respond(packet.owner, receipt, "true", event_id="prior")
        with self.assertRaises(ValueError):
            self.replay(store, packet)

    def test_real_mode_requires_current_packet_grant(self):
        store, packet, _ = self.fixture(synthetic=False)
        with self.assertRaises(ValueError):
            self.replay(store, packet)
        self.replay(store, packet, eligible_packets={packet.fingerprint})
