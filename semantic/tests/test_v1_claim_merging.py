import unittest

from written_ontology.v1 import Store
from written_ontology.v1.claim_merging import ClaimIdentityIndex, pooled_readings, review_bridge


def target(term, kind="activity", relationship="interest", action="", **details):
    return dict(term=term, type=kind, relationship=relationship, action=action, **details)


def reading(unit, term, reviewed, **overrides):
    fields = dict(request_sha256="a" * 64, response_sha256="b" * 64,
                  subject={"unit": unit, "term": term}, target=reviewed,
                  form="activity", tier="independent", relation="participation",
                  enjoyment_roles={"fixture-event": "indirect"})
    return {**fields, **overrides}


class ClaimIdentityTests(unittest.TestCase):
    def test_repeated_roles_are_collapsed_and_disagreement_kept_for_audit(self):
        maps = [dict(a="diagnostic", b="indirect"), dict(b="against", a="diagnostic"), {}]
        self.assertEqual(pooled_readings(maps), ({"a":"diagnostic"}, {"b":["against", "indirect"]}))
        self.assertEqual(pooled_readings(reversed(maps)), pooled_readings(maps))
        with self.assertRaises(ValueError):
            pooled_readings([dict(a="unclear")])

    def test_typed_subject_can_bind_interest_without_transfer_of_participation(self):
        original = target("Basque")
        practice = target("learning Basque", relationship="experience", action="tried")
        review = reading("language", "Basque", practice)
        bridge = review_bridge(original, review)
        self.assertIsNotNone(bridge)
        preference = target("learning Basque")
        index = ClaimIdentityIndex([original, practice, preference], bridges=[bridge])
        key, display, reason = index.resolve(original)
        self.assertEqual(display["term"], preference["term"])
        self.assertIn(review["response_sha256"], reason)
        self.assertEqual(key, index.resolve(preference)[0])
        self.assertNotEqual(key, index.resolve(practice)[0])

    def test_retargeting_missing_witness_and_parent_are_not_equivalence(self):
        original = target("freestyle swimming", parent="swimming")
        review = reading("pursuit", "swimming", target("swimming"))
        self.assertIsNone(review_bridge(original, review))
        noun = target("mandolin")
        play = target("playing mandolin", relationship="experience", action="tried")
        for override in (dict(enjoyment_roles={}), dict(scope_reason="activity_mismatch"),
                         dict(response_sha256=""), dict(tier="subordinate")):
            with self.subTest(override=override):
                self.assertIsNone(review_bridge(noun, reading("instrument","mandolin",play,**override)))
        self.assertIsNone(review_bridge(target("collecting mandolins"),
                                        reading("instrument","mandolin",play)))

    def test_conflicting_local_aliases_are_scoped_to_the_occurrence(self):
        source = target("unresolved label")
        left = target("left identity")
        right = target("right identity")
        links = [(source, left, "proof a"), (source, right, "proof b")]
        index = ClaimIdentityIndex([source, left, right], bridges=links)
        a = index.resolve(source, occurrence="claim a")
        b = index.resolve(source, occurrence="claim b")
        self.assertEqual(a[2], "ambiguous_alias")
        self.assertNotEqual(a[0], b[0])
        self.assertNotIn(a[0], {index.resolve(left)[0], index.resolve(right)[0]})
        with self.assertRaises(ValueError):
            index.resolve(source)

    def test_verified_names_and_typed_catalogue(self):
        group = target("Frost Bell", "group", public_name={"english":"Frost Bell","original":"雪鈴"})
        original = target("雪鈴", "group")
        names = ClaimIdentityIndex([original, group])
        self.assertEqual(names.resolve(original)[0], names.resolve(group)[0])
        untrusted = target("Frost Bell (雪鈴)", "group")
        names = ClaimIdentityIndex([untrusted, original])
        self.assertNotEqual(names.resolve(untrusted)[0], names.resolve(original)[0])

        store = Store(synthetic=True)
        store.register("w1", "work", "First Song", aliases=["Undertow"], seed=True)
        store.register("p1", "person", "First Writer", aliases=["Undertow"], seed=True)
        index = ClaimIdentityIndex([], store=store, owner="one")
        key, canon, _ = index.resolve(target("Undertow", "work"))
        self.assertEqual(canon["term"], "First Song")
        self.assertEqual(key, index.resolve(target("First Song","work"))[0])
        self.assertNotEqual(key, index.resolve(target("Undertow","person"))[0])
        store.register("w2", "work", "Last Song", aliases=["Undertow"], seed=True)
        self.assertEqual(index.resolve(target("Undertow","work"), occurrence="one")[2], "ambiguous_alias")
        self.assertEqual(index.resolve(target("Undertow","work",term_id="w1"))[0], key)

    def test_no_predicate_qualifier_or_owner_drift(self):
        target_a = target("Copper Arc", "work", relationship="experience", action="read")
        index = ClaimIdentityIndex([target_a], owner="x")
        for diff in [dict(action="watched"),dict(status="former"),dict(qualifier="school")]:
            variant = dict(target_a, **diff)
            self.assertNotEqual(index.resolve(variant)[0], index.resolve(target_a)[0])
            with self.assertRaises(ValueError):
                ClaimIdentityIndex([], bridges=[(target_a, variant, "proof")])
        with self.assertRaises(ValueError):
            index.resolve(dict(target_a, owner="y"))
        with self.assertRaises(ValueError):
            ClaimIdentityIndex([dict(target_a, owner="y")], owner="x")


if __name__ == "__main__":
    unittest.main()
