"""Synthetic regression cases for the offline assignment comparison."""
from hashlib import sha256
import json
import unittest

from compare_pseudoalignment import compare
from replay_claim_regions import build
from written_ontology.v1.pseudoalignment import align


def evidence(key, event, source="youtube", action="Liked video", context="Video"):
    return dict(id=key, stable_id="stable-" + key, event=event, source=source,
                action=action, date=None, context=context)


def assessment(key, roles, action=""):
    return dict(proposition=dict(term=key, key=key, type="activity", ids=list(roles), action=action,
                                 relationship="experience" if action else "interest"),
                pooled=dict(roles=roles))


def track(key, artist, album, genre="Folk"):
    return evidence(key, key, "music_library", "Library track",
                    f"{key} · {artist} · album={album} · genre={genre} · added=2025-01-01")


def replay(rows):
    raw = json.dumps(dict(evidence=rows, claims=[])).encode()
    data = dict(observations=rows, proposals=[], claims=[],
                verification=dict(predictions_byte_identical=True, saved_response_files_byte_identical=True,
                                  prediction_sha256=sha256(raw).hexdigest(), model_calls=0))
    return compare(data, build(data), raw)


class AssignmentTests(unittest.TestCase):
    def test_cross_source_resolution_and_one_vote_per_outing(self):
        def share(extra, *events):
            rows = [evidence("a", "first")]
            roles = {"a": "targeted"}
            for i, event in enumerate(events):
                key = f"b{i}"
                rows.append(evidence(key, event, "amazon", "Ordered"))
                roles[key] = "targeted"
            readings = [assessment("drawing", roles), assessment("painting", {"a": "targeted"})]
            result = align(rows, readings + extra)
            self.assertEqual(result, align(rows[::-1], (readings + extra)[::-1]))
            first = next(g for g in result["classes"] if "a" in g["ids"] and g["scope"] == "interest")
            self.assertAlmostEqual(sum(first["assigned"].values()), 1.)
            return first["assigned"]["drawing"]

        self.assertEqual(share([]), .5)
        self.assertEqual(share([], "first"), .5)
        self.assertEqual(share([], None), .5)
        extra = [assessment("drawing lesson", {"a": "diagnostic"}, "tried"),
                 assessment("tutorial", {"a": "diagnostic"}, "watched"),
                 assessment("counter", {"a": "against"}), assessment("context", {"a": "context"})]
        self.assertEqual(share(extra), .5)
        self.assertGreater(share([], "second"), .5)
        self.assertEqual(share([], "second"), share([], "second", "second"))

    def test_same_album_and_tied_alternatives_cannot_create_preferences(self):
        rows = [track("a", "A", "Volume I"), track("b", "A", "Volume I")]
        result = replay(rows)
        self.assertFalse(result["assessments"])
        group, = result["alignment"]["classes"]
        self.assertEqual(group["ids"], ["a", "b"])
        self.assertEqual(group["local"], group["assigned"])
        self.assertFalse(replay(rows + [track("c", "A", "Volume II")])["assessments"])

    def test_held_out_lead_adds_only_a_provisional_ask(self):
        result = replay([track("a", "A", "First"), track("b", "B", "Second")])
        item, = result["assessments"]
        self.assertEqual(item["proposition"]["term"], "Folk")
        self.assertEqual(item["proposition"]["ids"], ["a", "b"])
        self.assertFalse(item["proposition"]["can_infer"])
        self.assertEqual(item["pooled"]["decision"], "ask")
        self.assertIsNone(item["pooled"]["calibrated_probability"])
        self.assertTrue(all(r["decision"] == "suppress" for r in item["per_observation"].values()))
        self.assertEqual(result["comparison"]["gained"], result["comparison"]["repeated_fields"])
        self.assertEqual(result["comparison"]["ambiguous_review_only"], [])

    def test_metadata_cannot_restore_a_rejected_reading(self):
        item = assessment("A", {"a": "against"})
        item["proposition"]["type"] = "person"
        result = align([track("a", "A", "First")], [item])
        group, = result["classes"]
        self.assertNotIn("A", group["roles"])
        self.assertEqual(len(group["roles"]), 1)

    def test_scope_and_citations(self):
        row = evidence("a", "first")
        for flag in ("hidden", "excluded", "revoked"):
            with self.assertRaises(ValueError):
                align([{**row, flag: True}], [])
        with self.assertRaises(ValueError):
            align([row, dict(row, id="b", owner="other")], [])
        with self.assertRaises(ValueError):
            align([row], [assessment("unknown", {"b": "targeted"})])
        with self.assertRaises(ValueError):
            compare(dict(verification=dict(model_calls=0, saved_response_files_byte_identical=True,
                                           prediction_sha256="wrong")), {}, b"{}")
