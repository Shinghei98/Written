"""Membership, stance and eligibility regressions over synthetic data."""
import copy
import unittest

from region_propositions import proposals


class FrozenRegionMembershipTests(unittest.TestCase):
    def setUp(self):
        self.target = dict(type="activity", term="rowing", relationship="experience", action="tried")
        self.review = dict(form="activity", relation="participation", target=self.target,
                           target_match="different", claim_ids=["C1"], roles={"s":"targeted"},
                           enjoyment_roles={"s":"context"}, subject={"unit":"activity","term":"rowing"},
                           dimensions=dict(independence="unknown",rival="medium",specificity="medium"),
                           scope_reason="",tier="independent",motive="practice",value="high",
                           reason="An advance booking suggests they might have tried the activity.")
        self.claim = dict(id="C1", ids=["s"], annotation_status="proposed", basis="inferred",
                          annotation={**self.target,"relationship":"interest","action":""},
                          label="Interest in rowing",reason="There was a paid booking.",
                          eligibility=[self.review],previous_outcome="internal")
        self.data = dict(observations=[dict(id="s")],claims=[self.claim])

    def test_reading_targets_and_duplicate_join(self):
        twin = copy.deepcopy(self.claim)
        twin["id"] = "C2"
        twin["eligibility"][0]["claim_ids"] = ["C2"]
        rows = proposals(dict(self.data, claims=[self.claim,twin]))
        self.assertEqual(len(rows), 2)
        interest, experience = sorted(rows, key=lambda r:r["relationship"], reverse=True)
        self.assertEqual(interest["roles"], {"s":"context"})
        self.assertEqual(experience["roles"], {"s":"targeted"})
        self.assertEqual(experience["claim_ids"], ["C1","C2"])
        self.assertEqual(experience["ids"], ["s"])
        self.assertEqual(experience["prior"], [])
        self.assertEqual(interest["rival"], "unknown")

    def test_eligibility_history_and_across_target_citations(self):
        self.review.update(target={**self.target,"relationship":"interest","action":""},
                           target_match="record",form="record",value="low",enjoyment_roles={})
        row, = proposals(self.data)
        self.assertTrue(row["can_ask"])
        self.assertEqual(row["historical_value"], ["low"])
        self.review["roles"] = {"outside":"diagnostic"}
        with self.assertRaisesRegex(ValueError,"citation"):
            proposals(self.data)

    def test_missing_review_keeps_original_without_roles(self):
        self.claim["eligibility"] = []
        row, = proposals(self.data)
        self.assertEqual(row["roles"], {})
        self.assertFalse(row["can_infer"])

    def test_alias_pool_grades_the_union_with_order_identity(self):
        from replay_claim_regions import _score
        from written_ontology.v1 import Store

        store = Store(synthetic=True)
        store.register("craft-1", "activity", "Bookbinding", aliases=["Hand binding"], seed=True)
        labels = ["Bookbinding", "Hand binding", "Bookbinding"]
        claims, records = [], []
        for i, (label, event) in enumerate(zip(labels, ["order A", "order A", "order B"]), start=1):
            cid, eid = f"C{i}", f"E{i}"
            records.append(dict(id=eid, event=event, date="2025-03-01", source="shop", action="Ordered"))
            c = copy.deepcopy(self.claim)
            c.update(id=cid, ids=[eid], label=label)
            c["annotation"].update(term=label)
            c["eligibility"][0].update(form="record", target_match="record",
                target=dict(c["annotation"]), claim_ids=[cid], roles={eid:"targeted"}, enjoyment_roles={})
            claims.append(c)
        for n, expected in [(1,2),(2,2),(3,3)]:
            inventory = dict(claims=claims[:n], observations=records[:n])
            item, = proposals(inventory, store=store, verified_episode_ids={"order A","order B"})
            grade = _score(item, records[:n], None, isolated=False)
            self.assertEqual(grade["score"], expected)
            self.assertEqual(len(grade["roles"]), n)
            self.assertEqual(grade["decision"], "ask")
        opaque, = proposals(inventory, store=store)
        self.assertEqual(_score(opaque, records, None, isolated=False)["score"], 2)

    def test_verified_frozen_claim_can_nominate_without_imputing_evidence_roles(self):
        self.claim.update(eligibility=[],draft_key="c")
        self.data.update(proposals=[dict(key="c",disposition="replace",final_id="C1")])
        self.data["observations"][0]["action"] = "Camera capture"
        row, = proposals(self.data)
        self.assertTrue(row["frozen_nomination"] and row["can_ask"])
        self.assertFalse(row["can_infer"])
        self.assertEqual(row["roles"], {})
        self.data["observations"][0]["action"] = "Unverified AI interpretation"
        row, = proposals(self.data)
        self.assertFalse(row["can_ask"] or row["frozen_nomination"])
