"""Synthetic evidence only. Check region scoring and the separation of feedback targets."""
from dataclasses import replace
import json
import unittest

from written_ontology.v1.claim_regions import Boundary, Cutoffs, Feedback, VERSION, decide, fit_cutoffs


def record(id_, event, action="Subscribed"):
    return dict(id=id_, event=event, action=action, source="video")


def score(records, roles, **options):
    return decide(records, readings=roles, kind="person", relationship="interest", **options)


def feedback(owner, score_, **fields):
    fields.setdefault("relationship", "interest")
    role = {1:"indirect", 2:"targeted", 3:"diagnostic", 4:"diagnostic"}[score_]
    records = [record("a", "first"), record("b", "second")] if score_ == 4 else [record("a", "first")]
    prediction = decide(records, readings={r["id"]: role for r in records}, kind="person",
                        relationship=fields["relationship"])
    assert prediction["score"] == score_
    return Feedback(owner=owner, respondent=owner, proposition=f"prop-{score_}",
                    receipt=f"receipt-{owner}-{score_}", version=VERSION, granularity="specific",
                    score=score_, pattern=prediction["pattern"], probability=1., **fields)


class ClaimRegionsTests(unittest.TestCase):
    def test_individual_and_joint_scores_differ_only_with_independent_support(self):
        a, b, c = record("a", "outing"), record("b", "outing"), record("c", "different")
        roles = {"a": "targeted", "b": "targeted"}
        solo = score([a], {"a": "targeted"}, granularity="broad")
        same = score([a, b], roles, granularity="specific")
        self.assertEqual((solo["decision"], solo["score"]), ("ask", 2))
        self.assertEqual((same["decision"], same["score"], same["independent_events"]), ("ask", 2, 1))
        combined = score([a, b, c], {**roles, "c": "targeted"})
        self.assertEqual((combined["decision"], combined["score"]), ("ask", 3))
        additional = [record(str(i), str(i)) for i in range(100)]
        self.assertEqual(score(additional, {r["id"]: "targeted" for r in additional})["score"], 3)

    def test_one_record_supports_different_claims_without_fixed_experience_prerequisite(self):
        r = record("r", "visit", "Booking recorded")
        for relationship, role, expected_score in [
                ("experience", "diagnostic", 3), ("interest", "targeted", 2),
                ("interest", "indirect", 1)]:
            result = decide([r], readings={"r": role}, kind="activity", relationship=relationship,
                            action="tried" if relationship == "experience" else "")
            self.assertEqual((result["decision"], result["score"]), ("ask", expected_score))
            self.assertIsNone(result["calibrated_probability"])
            self.assertEqual(result["calibration_sample_count"], 0)

    def test_unknown_or_contradicted_support_and_review_only(self):
        r = record("r", None, "Followed")
        self.assertIsNone(score([r], None)["score"])
        self.assertEqual(score([r], {"r": "context"})["score"], 0)
        self.assertEqual(score([r], {"r": "diagnostic"}, rival="high")["decision"], "ask")
        hidden = score([r], {"r": "diagnostic"}, can_ask=False, can_infer=False)
        self.assertEqual((hidden["confidence"], hidden["decision"]), ("strong", "suppress"))
        with self.assertRaises(ValueError):
            score([dict(r, excluded=True)], {"r": "diagnostic"})
        with self.assertRaises(ValueError):
            score([r], {"outside-packet": "diagnostic"})

    def test_summary_or_missing_episode_cannot_corroborate(self):
        a, b = record("a", "summary", "Top artist"), record("b", None)
        result = score([a, b], {"a": "diagnostic", "b": "targeted"})
        self.assertEqual(result["roles"]["a"], "targeted")
        self.assertEqual((result["independent_events"], result["score"]), (0, 2))

    def test_two_order_lines_and_a_cross_source_receipt_count_as_one_purchase(self):
        item = dict(record("line-a", "order-1", "Ordered"), source="amazon", date="2020-07-11")
        copy = dict(item, id="receipt", source="photos", action="Screenshot")
        sibling = dict(item, id="line-b")
        later = dict(item, id="line-c", event="order-2")
        def purchase(rows):
            return decide(rows, readings={r["id"]: "targeted" for r in rows},
                          kind="activity", relationship="interest", independence="high")
        result = purchase([item, copy, sibling])
        self.assertEqual(result["positive_citations_by_episode"], {"order-1": ["line-a", "receipt", "line-b"]})
        self.assertEqual((result["independent_events"], result["score"]), (1, 2))
        # A second exact order on the same day is independent. Its item count is immaterial.
        second = purchase([item, copy, sibling, later])
        self.assertEqual((second["independent_events"], second["score"]), (2, 3))
        self.assertEqual(set(second["roles"]), {"line-a", "receipt", "line-b", "line-c"})

    def test_identical_outing_photos_without_episode_ids_cannot_establish_recurrence(self):
        rows = [dict(record(str(i), None, "Camera capture"), source="photos", date="2020-07-11")
                for i in range(5)]
        result = decide(rows, readings={r["id"]: "targeted" for r in rows},
                        kind="place", relationship="experience", action="visited")
        self.assertEqual(result["positive_citations_by_episode"], {})
        self.assertEqual((result["independent_events"], result["score"]), (0, 2))

    def test_low_or_unknown_reviewed_independence_blocks_corroboration(self):
        rows = [record("r1", "day1"), record("r2", "day2")]
        roles = {"r1": "targeted", "r2": "targeted"}
        for independence in ["unknown", "low"]:
            result = score(rows, roles, independence=independence)
            self.assertEqual(result["positive_episode_groups"], 2)
            self.assertIsNone(result["independent_events"])
            self.assertEqual(result["score"], 2)

    def test_two_cutoffs_change_from_separate_labels_and_round_trip(self):
        truth = [feedback("a", 3, truth=False), feedback("b", 4, truth=True)]
        only_truth = fit_cutoffs(truth)
        self.assertEqual(only_truth.boundaries["specific"], Boundary())
        examples = [*truth, feedback("a", 1, worth_asking=False),
                    feedback("b", 2, worth_asking=False), feedback("c", 3, worth_asking=True)]
        fitted = fit_cutoffs(examples)
        self.assertEqual(fitted.boundaries["specific"], Boundary(ask=3))
        self.assertEqual(fitted.boundaries["unknown"], Boundary(ask=3))
        self.assertEqual(Cutoffs.from_dict(json.loads(json.dumps(fitted.to_dict()))), fitted)
        r = record("a", "event")
        self.assertEqual(score([r], {"a": "targeted"}, granularity="specific", cutoffs=fitted)["decision"],
                         "suppress")
        self.assertEqual(score([r], {"a": "diagnostic"}, granularity="specific", cutoffs=fitted)["decision"],
                         "ask")

    def test_null_or_one_class_or_single_owner_and_tie_preserve_prior(self):
        initial = Cutoffs()
        for rows in [[], [feedback("a", 1), feedback("b", 3)],
                     [feedback("a", 3, truth=False), feedback("b", 4, truth=False)],
                     [feedback("a", 1, truth=False), feedback("a", 3, truth=True)],
                     [feedback("a", 2, truth=False), feedback("b", 4, truth=True)]]:
            fitted = fit_cutoffs(rows)
            self.assertEqual(fitted.boundaries, initial.boundaries)
            self.assertFalse(any(fitted.inference("interest", c.score, c.pattern)[0] for c in fitted.calibration))

    def test_retries_conflicting_receipts_reviewer_and_inclusion_probability(self):
        no, yes = feedback("a", 2, truth=False), feedback("b", 3, truth=True)
        self.assertEqual(fit_cutoffs([no, no, yes]), fit_cutoffs([no, yes]))
        for changed in [dict(respondent="reviewer"), dict(probability=0.), dict(version="other"),
                        dict(worth_asking="skip"), dict(pattern="injected")]:
            with self.assertRaises(ValueError):
                replace(no, **changed)
        with self.assertRaises(ValueError):
            fit_cutoffs([no, replace(no, receipt="different")])

    def test_inclusion_weight_changes_estimated_truth_probability(self):
        mistaken = feedback("a", 3, truth=False)
        true = feedback("b", 3, truth=True)
        self.assertEqual(fit_cutoffs([mistaken, true]).cell("interest", 3, true.pattern).probability, .5)
        biased = fit_cutoffs([mistaken, replace(true, probability=.1)])
        self.assertGreater(biased.cell("interest", 3, true.pattern).probability, .5)

    def test_pooled_confirmations_promote_without_question_value_labels_or_extrapolation(self):
        rows = [replace(feedback(str(i), 2, truth=True), granularity=("specific", "broad")[i%2])
                for i in range(25)]
        rows.append(feedback("unanswered", 1))
        r = record("a", "event")
        self.assertEqual(score([r], {"a":"targeted"}, cutoffs=fit_cutoffs(rows[:3]))["decision"], "ask")
        policy = fit_cutoffs(rows)
        promoted = score([r], {"a": "targeted"}, cutoffs=policy)
        self.assertEqual((promoted["decision"], promoted["calibration_sample_count"]), ("infer", 25))
        self.assertGreater(promoted["calibration_interval"][0], .8)
        self.assertIsNone(policy.cell("experience", 2, rows[0].pattern))
        self.assertIsNone(policy.cell("interest", 1, rows[-1].pattern))
        false = [feedback(f"negative-{i}", 2, truth=False) for i in range(20)]
        changed = score([r], {"a": "targeted"}, cutoffs=fit_cutoffs(rows + false))
        self.assertEqual(changed["decision"], "ask")
        self.assertLess(changed["calibrated_probability"], promoted["calibrated_probability"])
        repeated_owner = [replace(feedback("same", 2, truth=True), proposition=str(i), receipt=str(i))
                          for i in range(30)]
        self.assertEqual(score([r], {"a": "targeted"}, cutoffs=fit_cutoffs(repeated_owner))["decision"], "ask")
        with self.assertRaisesRegex(ValueError, "cannot authorize"):
            Boundary(ask=1, infer=1)
        overridden = Cutoffs(dict(Cutoffs().boundaries, specific=Boundary(ask=3)))
        with self.assertRaisesRegex(ValueError, "shared starting boundary"):
            fit_cutoffs(rows, initial=overridden)

    def test_promotion_does_not_cross_unseen_actions_or_target_types(self):
        policy = fit_cutoffs([feedback(str(i), 2, truth=True) for i in range(25)])
        roles = {"a":"targeted"}
        for kind, action in [("person", "Liked video"), ("activity", "Booking recorded"),
                             ("activity", "Subscribed")]:
            result = decide([record("a", "x", action)], readings=roles, kind=kind,
                            relationship="interest", cutoffs=policy)
            self.assertEqual((result["score"], result["decision"]), (2, "ask"))
            self.assertIsNone(result["calibrated_probability"])

    def test_tune_precision_on_separate_owners_only(self):
        # Medium tier's 15/15 lower bound is just below the default 80% cutoff.
        rows = [feedback(f"train-{i}", 2, truth=True) for i in range(15)]
        rows.extend(feedback(f"train-{i}", 1, truth=False) for i in range(15))
        held = [feedback(f"held-{i}", 2, truth=True) for i in range(5)]
        held.extend(feedback(f"held-{i}", 1, truth=False) for i in range(5))
        self.assertEqual(fit_cutoffs(rows, validation=held[:5]).infer_target, .8)
        fitted = fit_cutoffs(rows, validation=held)
        self.assertLess(fitted.infer_target, .8)
        r = record("a", "e")
        self.assertEqual(score([r], {"a":"targeted"}, cutoffs=fitted)["decision"], "infer")
        self.assertEqual(score([r], {"a":"indirect"}, cutoffs=fitted)["decision"], "ask")
        with self.assertRaisesRegex(ValueError, "disjoint owners"):
            fit_cutoffs(rows, validation=[*held, rows[0]])
