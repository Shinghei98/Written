"""Only the direct reader can grant a current finding its subject and citations."""
from dataclasses import replace
from unittest import TestCase

from jsonschema import Draft202012Validator

import direct_claims
import run_sol_analysis as sol
import swipe_receipts as sr
from test_direct_pooling import direct


def finding(target, name, *ids, role="targeted", original=None, parent=None, enjoyment="context"):
    """A direct response against a packet with one or many observations."""
    _, row = direct(target, name, 1, role, enjoyment, parent)
    for group in row["evidence"]:
        group["ids"] = list(ids)
    if original is not None:
        row["original"] = original
    return row


def bound(observations, *rows):
    job = direct_claims.investigation(observations)
    raw = dict(findings=list(rows))
    result = sol._validate(job, raw)
    direct_claims.bind(job, result, dict(request=sr.digest(job.payload), response_sha256=sr.digest(raw)))
    return job, result


def packet(observations, *rows, keys=None, snapshot="2025-06-01"):
    """Build a sealed-shaped inventory  from one bound reply."""
    job, result = bound(observations, *rows)
    if result["rejected"] or len(result["items"]) != len(rows):
        raise AssertionError(result["rejected"])
    return reviewed_packet(job, result, keys=keys, snapshot=snapshot)


def reviewed_packet(job, result, *, keys=None, snapshot="2025-06-01"):
    observations = job.cards
    claims, entries = [], {}
    for n, item in enumerate(result["items"], 1):
        key = keys[n-1] if keys else f"c{n}"
        entries[key] = item["entry"]
        claims.append(dict(item["claim"], id=key, ontology=item["annotation"]))
    data = dict(review_mode=sol.DIRECT, model=sol.MODEL, snapshot=snapshot, synthetic=True, evidence=observations,
                investigation=result["investigation"], claims=claims, eligibility=entries)
    return data, result["items"]


class CompositionContract(TestCase):
    def setUp(self):
        self.evidence = [dict(id="e", source="x", action="Bookmark", context="Coastal ecology",
                              date="2025-02-08", event="outing")]
        self.row = finding("specialty", "coastal ecology", 1, parent="ecology")

    def test_reader_keeps_the_parent_without_inventing_modifier_citations(self):
        job, result = bound(self.evidence, self.row, finding("topic", "ecology", 1))
        self.assertEqual(job.ontology, sol.DIRECT)
        first, second = [i["entry"]["decisions"][0] for i in result["items"]]
        self.assertEqual(first["composition"], "refinement")
        self.assertEqual(first["parents"], ["ecology"])
        self.assertEqual(second["composition"], "single")

    def test_legacy_judgment_does_not_override_a_current_finding(self):
        for extra in (dict(composition="keep"), dict(refs=[1]), dict(tier="independent")):
            _, result = bound(self.evidence, dict(self.row, **extra), self.row)
            self.assertEqual(sum(result["rejected"].values()), 1)
            good, = result["items"]
            self.assertEqual(good["claim"]["ids"], ["e"])
            self.assertEqual(good["entry"]["origin"], sol.DIRECT)

    def test_record_is_a_distinct_target_and_has_no_composition(self):
        job, result = bound(self.evidence, finding("listened", "Coastal sounds", 1))
        item, = result["items"]
        decision, = item["entry"]["decisions"]
        self.assertEqual(decision["form"], "record")
        self.assertNotIn("composition", decision)
        schema = Draft202012Validator(job.schema)
        self.assertFalse(schema.is_valid(dict(findings=[dict(self.row, target="residence")])))
        self.assertFalse(schema.is_valid(dict(rows=[self.row], omit=[])))

