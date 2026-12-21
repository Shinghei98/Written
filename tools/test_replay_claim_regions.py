import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from replay_claim_regions import build, save


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.observations = [
            dict(id="s1", stable_id="stable1", source="calendar", action="Booked", event="outing",
                 context="<private booking>", date=None),
            dict(id="s2", stable_id="stable2", source="photos", action="Screenshot", event="outing",
                 context="Booking screenshot.", date=None),
            dict(id="s3", stable_id="stable3", source="music", action="Recently played", event=None,
                 context="A recording.", date=None),
        ]
        self.data = dict(observations=self.observations, claims=[], proposals=[],
                         verification=dict(predictions_byte_identical=True))
        self.item = dict(key="R1", claim_ids=["C1"], term="Example city", type="place", relationship="experience",
                         action="visited", ids=["s1","s2"], roles={}, parent="", granularity="specific",
                         rival="unknown", independence="low", reason="Saved reviewed claim.",
                         eligibility_reason="frozen nomination", description="Visited Example city.",
                         prior=[], can_ask=True, can_infer=False, frozen_nomination=True)

    def test_pooled_nomination_does_not_rate_individual_records(self):
        with patch("replay_claim_regions.proposals", return_value=[self.item]):
            result = build(self.data)
        assessment, = result["assessments"]
        self.assertEqual(assessment["pooled"]["decision"], "ask")
        self.assertIsNone(assessment["pooled"]["score"])
        self.assertTrue(all(r["score"] is None and r["decision"] == "suppress"
                            for r in assessment["per_observation"].values()))
        self.assertEqual([len(o["links"]) for o in result["report"]["observations"]], [1,1,0])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            save(result, folder)
            self.assertIn("&lt;private booking&gt;", (folder / "claim-regions.html").read_text())
            self.assertEqual((folder / "result.json").stat().st_mode & 0o777, 0o600)

    def test_shared_citations_each_point_to_their_own_claim(self):
        tried = dict(self.item, roles={"s1":"targeted","s2":"context"}, frozen_nomination=False)
        like = dict(tried, key="R2", relationship="interest", action="", roles={"s1":"context","s2":"context"})
        with patch("replay_claim_regions.proposals", return_value=[tried, like]):
            report = build(self.data)["report"]
        self.assertEqual([r["pooled_decision"] for r in report["claims"]], ["ask","suppress"])
        self.assertEqual([r["decision"] for r in report["observations"][1]["links"]], ["suppress","suppress"])

    def test_partial_pool_keeps_independent_evidence_and_same_episode_cancellation(self):
        from written_ontology.v1.claim_regions import decide_pool

        rows = self.observations[:2]
        options = dict(readings={"s1":"targeted"}, kind="event", relationship="experience", action="attended")
        grade = decide_pool(rows, **options)
        self.assertEqual((grade["decision"], grade["score"], grade["ungraded_evidence_ids"]), ("ask", 2, ["s2"]))
        self.assertIsNone(grade["pattern"])
        canceled = decide_pool([rows[0], dict(rows[1], action="Cancelled entry")], **options)
        self.assertEqual((canceled["decision"], canceled["roles"]["s2"]), ("suppress", "against"))


if __name__ == "__main__":
    unittest.main()
