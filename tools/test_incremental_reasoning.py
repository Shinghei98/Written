"""Synthetic observations, global inference and signed-cache regressions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import direct_claims
import incremental_sol
import run_sol_analysis as sol
from test_composition_contract import finding
from test_live_card_policy import report


class IncrementalReasoning(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cards = report("Station visit", "Rail ticket", "Station photography")["evidence"]
        for card, source in zip(self.cards, ("youtube","amazon","youtube")):
            card.update(source=source)
        self.job = direct_claims.investigation(self.cards)
        self.call = self.enterContext(patch.object(sol, "_codex"))
        self.enterContext(patch("subprocess.Popen",side_effect=AssertionError("offline only")))

    def session(self, secret=b"g"*32):
        return incremental_sol.Session(self.root/"cache",secret)

    def test_global_can_reframe_a_single_source_and_link_multiple_sources(self):
        job = self.job
        self.call.return_value = dict(findings=[
            finding("topic","a",1,3), finding("topic","b",1,88),
            finding("topic","railways",1,2)])
        result = self.session().read(job,self.root,None)
        self.assertEqual(result["rejected"],{"unknown-id":1})
        self.assertEqual([c["ids"] for c in result["claims"]],[["e1","e3"],["e1","e2"]])
        self.assertEqual(result["items"][1]["slot"],3)
        self.assertEqual(self.session().read(job,self.root,None),result)
        self.call.assert_called_once()

    def test_malformed_name_never_reenters_through_pooled_context(self):
        from test_composition_contract import bound
        rows = report("River","River")["evidence"]
        for target in ("creator","interest_work","topic"):
            _, result = bound(rows,finding(target,"River",1,original="???"),
                              finding(target,"River",2,role="context"),finding("topic","geology",2))
            if target == "creator":
                self.assertEqual(result["rejected"], {"invalid-finding":1, "unsupported-identity-role":1})
                self.assertEqual([item["slot"] for item in result["items"]], [3])
                continue
            self.assertEqual(result["rejected"],{"invalid-finding":1})
            self.assertEqual([item["slot"] for item in result["items"]],[2,3])
            self.assertEqual(result["items"][0]["roles"],{"e2":"context"})

    def test_global_cannot_retain_a_source_proposal(self):
        self.assertEqual(set(self.job.payload), {"evidence", "by_field"})
        for stale in (dict(keep=[]), dict(keep=[1]), dict(observations=[]), dict(music={})):
            with self.assertRaisesRegex(ValueError, "invalid-response-envelope"):
                sol._validate(self.job, dict(findings=[], **stale))

    def test_index_cannot_change_which_action_a_number_cites(self):
        self.assertEqual(self.job.payload["evidence"][0][0], 2)
        result = sol._validate(self.job, dict(findings=[finding("topic","railways",1)]))
        self.assertEqual(result["claims"][0]["ids"], ["e1"])
        self.job.payload["by_field"].append(["artist","Injected", [1,2]])
        with self.assertRaisesRegex(sol.AnalysisError, "changed-investigation-evidence"):
            sol._validate(self.job, dict(findings=[]))

    def test_broken_envelope_does_not_rescan_split_or_make_an_empty_receipt(self):
        self.call.return_value = {"claims":[]}
        for _ in range(2):
            session = self.session()
            with self.assertRaisesRegex(sol.RequestExhausted, "invalid-envelope"):
                session.read(self.job,self.root,None)
            self.assertFalse(list(session.root.glob("*.json")))
        self.call.assert_called_once()
        self.call.return_value = dict(findings=[finding("topic","travel",2)])
        self.assertEqual(len(self.session(b"x"*32).read(self.job,self.root,None)["claims"]),1)
        self.assertEqual(self.call.call_count,2)

    def test_vision_can_abstain_but_never_make_a_claim(self):
        job = sol.Job("vision", dict(evidence=sol._rows(self.cards)), self.cards, sol.VISION)
        raw = dict(observations=[dict(id=1, observation="Mural"), dict(id=2, observation="unresolved"),
                                 dict(id=3, observation="Hall")])
        result = sol._validate(job, raw)
        self.assertEqual(result["observations"], {"e1":"Mural", "e2":"unresolved", "e3":"Hall"})
        self.assertEqual(result["claims"], [])
        with self.assertRaisesRegex(ValueError, "invalid-response-envelope"):
            sol._validate(job, dict(raw, findings=[finding("topic", "Painting", 1)]))

    def test_report_cannot_be_dispatched_to_an_observation_reader(self):
        row = dict(self.cards[0], source="chatgpt", action="Unverified AI interpretation",
                   context="The traveler may enjoy train trips. No ticket was bought.")
        with self.assertRaisesRegex(sol.AnalysisError, "unsupported-reader"):
            self.session().read(sol.Job("observe", {}, [row], sol.VISION), self.root, None)
        self.call.assert_not_called()

    def test_only_transport_retries_and_each_send_rechecks_authorization(self):
        self.call.side_effect = [sol.AnalysisError("network"),dict(findings=[])]
        with patch("run_sol_analysis.time.sleep") as delay:
            check = []
            self.session().read(self.job,self.root,lambda:check.append(True))
            self.assertEqual(check,[True,True])
            delay.assert_called_once()
        self.assertEqual(self.call.call_count,2)
