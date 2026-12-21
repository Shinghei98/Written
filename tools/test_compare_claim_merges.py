from copy import deepcopy
import unittest

from compare_claim_merges import audit, render


def fixture():
    records = [dict(id="a", source="shop", action="Ordered", event="one", context="Purchase"),
               dict(id="b", source="calendar", action="Logged", event="two", context="Practice")]

    def rating(ids, score):
        return dict(roles={k: "targeted" for k in ids}, confidence="moderate", score=score, decision="ask",
                    positive_episode_groups=len(ids), independent_events=len(ids))

    def assessment(key, ids, claim_ids):
        return dict(proposition=dict(key=key, ids=ids, term=key, type="activity", relationship="experience",
                                     action="tried", claim_ids=claim_ids),
                    pooled=rating(ids, len(ids)+1), per_observation={k:rating([k], 2) for k in ids})

    before = dict(verification=dict(model_calls=0, predictions_byte_identical=True,
                                    saved_response_files_byte_identical=True, prediction_sha256="fixture"),
                  cutoffs={"version":"v"}, report=dict(observations=records),
                  assessments=[assessment("m1", ["a"], ["C1"]), assessment("m2", ["a","b"], ["C2"])])
    after = deepcopy(before)
    merged = assessment("pooled", ["a","b"], ["C1","C2"])
    merged["proposition"]["merge_members"] = ["m1","m2"]
    after["assessments"] = [merged]
    return before, after


class CompareClaimMergesTests(unittest.TestCase):
    def test_shared_order_counts_once_in_a_merge(self):
        before, after = fixture()
        records, groups = audit(before, after)
        self.assertEqual(len(records), 2)
        self.assertEqual(len(groups[0][1]), 2)
        self.assertIn("changed by +0", render(before, after))

    def test_reject_evidence_loss_cross_relation_or_orphaned_member(self):
        for field, value in [("ids", ["a"]), ("relationship", "interest"), ("merge_members", ["m1"])]:
            with self.subTest(field=field):
                before, after = fixture()
                after["assessments"][0]["proposition"][field] = value
                with self.assertRaises(ValueError):
                    audit(before, after)

    def test_reject_mismatched_snapshot(self):
        before, after = fixture()
        after["report"]["observations"][0]["context"] = "Other purchase"
        with self.assertRaisesRegex(ValueError, "frozen evidence"):
            audit(before, after)


if __name__ == "__main__":
    unittest.main()
