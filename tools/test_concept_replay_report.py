"""Synthetic offline report checks, independent of model or participant data."""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
import json
import re
from unittest import TestCase

from concept_replay_report import render


def example():
    record = dict(id="E1", source="photos", action="Screenshot", date=None,
                  context="金継ぎ — class flyer", event="outing", scan="PRIVATE_SCAN")
    claim = dict(label="Ceramics", kind="interest", confidence="tentative",
                 reason="A workshop flyer", ids=["E1", "E1"])
    card = dict(id="Q1", question="Do you like ceramics?", intent="concept_preference",
                evidence_ids=["E1"], answer="PRIVATE_ANSWER")
    return dict(
        model="test", evidence=[record, dict(record, id="E2", context="PRIVATE_UNUSED")],
        old=dict(claims=[claim], questions=[card]),
        new=dict(claims=[dict(claim, motive="Interest in repair", alternative="A gift")], questions=[]),
        claim_delta=[dict(status="same", old_id="old-1", new_id="new-1", shared=1, related=[])],
        card_delta=[dict(status="previous", old_id="Q1", shared=0)],
    )


def embedded(page):
    return json.loads(page.split('id="data">')[1].split("</script>")[0])


class ConceptReplayReport(TestCase):
    def test_only_visible_fields_and_referenced_evidence_survive(self):
        payload = example()
        original = deepcopy(payload)
        page = render(payload)
        self.assertEqual(payload, original)
        self.assertNotIn("PRIVATE_", page)
        data = embedded(page)
        self.assertEqual(len(data["evidence"]), 1)
        self.assertIsNone(data["evidence"][0]["date"])
        self.assertEqual(data["evidence"][0]["context"], "金継ぎ — class flyer")
        self.assertEqual(data["old"]["claims"][0]["id"], "old-1")
        self.assertEqual(data["new"]["claims"][0]["ids"], ["E1"])
        self.assertEqual(data["new"]["claims"][0]["alternative"], "A gift")

    def test_untrusted_text_is_inert_and_policy_matches_exact_scripts_and_style(self):
        payload = example()
        bad = '</script><img src="https://example.invalid"><script>bad()</script>&'
        payload["evidence"][0]["context"] = payload["new"]["claims"][0]["label"] = bad
        page = render(payload)
        self.assertEqual(embedded(page)["evidence"][0]["context"], bad)
        self.assertNotIn("<img", page)
        self.assertNotIn(".innerHTML", page)
        self.assertIn("default-src 'none'", page)
        self.assertIn("connect-src 'none'", page)
        for tag in ("script", "style"):
            content, = re.findall(f"<{tag}>(.*?)</{tag}>", page, re.S)
            digest = b64encode(sha256(content.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{digest}'", page)

    def test_unknown_or_ambiguous_references_fail(self):
        for mutation in (
            lambda d: d["evidence"].pop(0),
            lambda d: d["evidence"].append(d["evidence"][0]),
            lambda d: d["old"]["questions"].append(d["old"]["questions"][0]),
            lambda d: d["card_delta"][0].update(old_id="absent"),
            lambda d: d["card_delta"][0].update(related=["absent"]),
            lambda d: d["claim_delta"][0].update(status="invalid"),
        ):
            payload = example()
            mutation(payload)
            with self.assertRaises(ValueError):
                render(payload)
