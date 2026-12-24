"""Synthetic contracts for resolving names within a permitted Memory inventory."""
from unittest import TestCase

import claim_review
from written_ontology.v1 import memory_terms


def item(ref, label, *, kind="work", action="", heading=None, role=None):
    relationship = "experience" if action else "interest"
    tag = dict(term=label, type=kind, relationship=relationship, action=action, basis="observed",
               domain="Music" if kind in {"group", "person"} else "", parent="")
    claim = dict(id=ref, kind=relationship, label=label, ontology=tag, ids=[ref], confidence="supported",
                 reason=f"Independent citation {ref}")
    decision = dict(memory_term=label if heading is None else heading)
    if role:
        decision["list_class"] = role
    return claim, decision


def report(*items):
    return dict(model="synthetic", claims=[c for c, _ in items],
                eligibility={c["id"]: dict(decisions=[d]) for c, d in items},
                evidence=[dict(id=c["id"], source="library", action="saved", date="", context=c["label"])
                          for c, _ in items])


class MemoryAliasTests(TestCase):
    def test_same_type_aliases_join_in_both_views_and_keep_each_citation(self):
        pair = {"english": "Glass Forest", "original": "La Forêt de verre"}
        data = report(item("1", "Glass Forest", heading=pair, action="read"),
                      item("2", "La Forêt de verre", action="watched"), item("3", "Glass Forest"),
                      item("4", "La Forêt de verre", kind="group"))
        terms = memory_terms.report_index(data["claims"], data["eligibility"])
        self.assertEqual([t["claim_ids"] for t in terms], [["1", "2", "3"], ["4"]])
        origins = {}
        claims, _, _ = claim_review.inventory(data, "sealed", (), origin_rows=origins)
        self.assertEqual(len(claims), 4)
        grouped = memory_terms.entries(claims)
        self.assertEqual([(t["term_id"], t["term_label"]) for t in grouped],
                         [(t["term_id"], t["term_label"]) for t in terms])
        for c in claims:
            origin, = origins[c["id"]]
            self.assertEqual(c["reason"], origin["reason"])
            self.assertEqual(len(c["evidence"]), 1)
            self.assertEqual(c["evidence"][0]["context"], origin["label"])
        reduced, _, _ = claim_review.inventory(data, "sealed", {"1"})
        self.assertEqual(len(memory_terms.entries(reduced)), 3)

    def test_conflicting_verified_pairs_keep_their_own_children_and_edits(self):
        data = report(item("a", "Wren (青鳥)"), item("b", "Wren (赤鳥)"), item("c", "Wren"),
                      item("d", "青鳥", action="read"))
        claims, _ = claim_review.project(data, "sealed", (), correction_ids={c["id"]: "same-old-card"
                                                                             for c in data["claims"]})
        self.assertEqual(len(claims), 4)
        self.assertNotIn("same-old-card", [c["id"] for c in claims])
        terms = memory_terms.report_index(data["claims"], data["eligibility"])
        self.assertEqual([t["claim_ids"] for t in terms], [["a", "d"], ["b"], ["c"]])
        self.assertIsNone(terms[2]["term_id"])
        self.assertEqual([t["term_id"] for t in terms], [t["term_id"] for t in memory_terms.entries(claims)])
        self.assertEqual({t["term_label"]: t["term_id"] for t in terms},
                         {t["term_label"]: t["term_id"] for t in
                          memory_terms.report_index(list(reversed(data["claims"])), data["eligibility"])})

    def test_music_roles_keep_their_reasons_and_sources_beneath_one_person(self):
        data = report(item("one", "Rowan Lane", kind="person", role="performer"),
                      item("two", "Rowan Lane", kind="person", role="composer"))
        claims, _, _ = claim_review.inventory(data, "sealed", ())
        heading, = memory_terms.entries(claims)
        self.assertEqual(len(heading["claims"]), 2)
        self.assertEqual([c["memory_lists"] for c in claims], [["Performers"], ["Composers"]])
        self.assertEqual(len({c["id"] for c in claims}), 2)
        self.assertEqual([c["reason"] for c in claims], [c["reason"] for c in data["claims"]])
        self.assertTrue(all(len(c["evidence"]) == 1 for c in claims))
        for entry in data["eligibility"].values():
            del entry["decisions"][0]["memory_term"]
        archived, _, _ = claim_review.inventory(data, "sealed", ())
        self.assertEqual([c["id"] for c in archived], [claim_review.claim_id(data["claims"][0])])
