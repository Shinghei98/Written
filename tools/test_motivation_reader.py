"""Synthetic packet and response regressions for the isolated proposition reader."""
import unittest

from motivation_reader import validate
from motivation_trial import assess
from written_ontology.v1 import Packet


def packet(*rows):
    return Packet("fixture-owner", "fixture-reader", [
        dict(row, owner="fixture-owner", synthetic=True) for row in rows
    ], allowed_sources={r["source"] for r in rows}, synthetic=True)


def proposal(**changes):
    row = dict(term="Ceramics fair", type="event", relationship="experience", action="attended",
               basis="observed", evidence=[dict(id="E1", role="diagnostic")],
               reason="Attendance was logged at the ceramics fair.", rival="")
    return {**row, **changes}


class MotivationReaderTests(unittest.TestCase):
    def setUp(self):
        self.ticket = dict(id="E1", source="calendar", action="Booking recorded",
                           context="One advance ticket for the ceramics fair.", date="2030-02", event="fair")
        self.visit = dict(self.ticket, action="attended", context="Attendance recorded for the ceramics fair.")
        self.report = dict(id="E2", source="chatgpt", action="Unverified AI interpretation",
                           context="Generated text that must be withheld.", event=None)

    def test_two_relationships_can_share_one_event(self):
        p = packet(self.visit)
        interest = proposal(relationship="interest", action="", basis="inferred",
                            evidence=[dict(id="E1", role="indirect")],
                            reason="A visit could reflect curiosity.", rival="Could be accompanying a friend.")
        expected = [proposal(), interest]
        self.assertEqual(validate(p, dict(proposals=expected)), expected)

    def test_plan_can_raise_a_hypothesis_but_cannot_record_attendance(self):
        p = packet(self.ticket)
        with self.assertRaisesRegex(ValueError, "matching recorded act"):
            validate(p, dict(proposals=[proposal()]))
        tentative = proposal(basis="inferred", evidence=[dict(id="E1", role="targeted")],
                             reason="The advance ticket suggests a possible visit.",
                             rival="Attendance was unrecorded.")
        self.assertEqual(validate(p, dict(proposals=[tentative])), [tentative])

    def test_unverified_material_cannot_establish_a_claim(self):
        p = packet(self.visit, self.report)
        references = [dict(id="E1", role="targeted"), dict(id="E2", role="diagnostic")]
        with self.assertRaisesRegex(ValueError, "context only"):
            validate(p, dict(proposals=[proposal(evidence=references)]))
        references[1]["role"] = "context"
        with self.assertRaisesRegex(ValueError, "personal statement"):
            validate(p, dict(proposals=[proposal(evidence=references, basis="reported")]))
        with self.assertRaisesRegex(ValueError, "positive eligible evidence"):
            validate(p, dict(proposals=[proposal(evidence=references[1:], basis="inferred")]))

    def test_reject_bad_schema_citations_and_type_action_pair(self):
        p = packet(self.visit)
        for row in [
                proposal(evidence=[]), proposal(evidence=[dict(id="not-sent", role="targeted")]),
                proposal(evidence=[dict(id="E1", role="targeted")]*2), proposal(type="concept"),
                proposal(vote="yes"), proposal(evidence=[dict(id="E1", role="context")]),
                proposal(evidence=[dict(id="E1", role="maybe")])]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                validate(p, dict(proposals=[row]))
        merged, = assess(p, dict(proposals=[proposal(), proposal(term="CERAMICS FAIR")]))
        self.assertEqual(merged["evidence_ids"], ["E1"])
        self.assertEqual(merged["independent_events"], 1)

    def test_distinct_citations_from_one_event_still_count_once(self):
        copy = dict(self.visit, id="E2", action="Screenshot", source="photos")
        p = packet(self.visit, copy)
        row = proposal(evidence=[dict(id="E1", role="diagnostic"),
                                 dict(id="E2", role="targeted")])
        result, = assess(p, dict(proposals=[row]))
        self.assertEqual(result["outcome"], "ask")
        self.assertEqual(result["evidence_ids"], ["E1", "E2"])
        self.assertEqual(result["independent_events"], 1)

    def test_semantic_proposal_receives_a_region_without_a_second_model_call(self):
        r = dict(self.visit, source="video", action="Subscribed", context="A creator's own channel.")
        row = proposal(term="Example creator", type="person", relationship="interest", action="",
                       basis="inferred", reason="The user subscribed to the creator's own channel.")
        result, = assess(packet(r), dict(proposals=[row]))
        self.assertIn(result["outcome"], ("infer", "ask", "suppress"))
        self.assertEqual(result["granularity"], "specific")
        self.assertEqual(result["evidence_ids"], ["E1"])

    def test_reviewed_aliases_pool_independent_orders_and_do_not_duplicate_line_items(self):
        from written_ontology.v1 import Store

        store = Store(synthetic=True)
        store.register("craft-1", "activity", "Bookbinding", aliases=["Hand binding"], seed=True)
        purchases = [
            dict(self.ticket, id=key, source="shop", action="Ordered", event=episode,
                 context="A purchase of bookbinding supplies.")
            for key, episode in (("line-a","order-a"),("line-b","order-a"),("line-c","order-b"))]
        hypotheses = [
            proposal(term=term, type="activity", relationship="interest", action="", basis="inferred",
                     evidence=[{"id":item["id"],"role":"targeted"}],
                     reason="The supplies were selected for binding books.")
            for item, term in zip(purchases, ["Hand binding","Bookbinding","Bookbinding"])]
        p = packet(*purchases)
        results = [assess(p, dict(proposals=hypotheses[:n]), store=store)[0] for n in (1, 2, 3)]
        self.assertEqual([r["score"] for r in results], [2, 2, 3])
        self.assertEqual([r["independent_events"] for r in results], [1, 1, 2])
        self.assertEqual(results[-1]["evidence_ids"], ["line-a","line-b","line-c"])
        self.assertTrue(all(r["decision"] == "ask" for r in results))


if __name__ == "__main__":
    unittest.main()
