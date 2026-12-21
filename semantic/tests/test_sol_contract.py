import unittest

from written_ontology.sol_contract import validate_claims


class SolContractTests(unittest.TestCase):
    def setUp(self):
        self.evidence = [
            {"id": "e1", "source": "mixed", "action": "recorded", "context": "", "date": None, "event": None},
        ]
        self.claim = {
            "label": "Scoped claim",
            "kind": "interest",
            "confidence": "tentative",
            "reason": "One episode with uncertain interpretation.",
            "ids": ["e1"],
        }

    def test_claim_validation_preserves_response(self):
        self.assertEqual(validate_claims([self.claim], self.evidence), [self.claim])
        self.assertEqual(validate_claims([], []), [])

    def test_invalid_shape_and_citations_fail(self):
        for patch in (
            {"ids": []}, {"ids": "e1"}, {"ids": [False]}, {"ids": ["e2"]},
            {"ids": ["e1", "e1"]}, {"ids": [" e1"]}, {"label": " "},
            {"reason": None}, {"kind": []}, {"confidence": "certain"}, {"extra": None},
        ):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate_claims([self.claim | patch], self.evidence)
        with self.assertRaises(ValueError):
            validate_claims([self.claim], [])
        with self.assertRaises(ValueError):
            validate_claims(self.claim, self.evidence)
