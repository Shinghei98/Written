"""Owner-reviewed exclusions. Only fictional evidence, no accounts or model calls."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import claim_review
import compile_term_policy
import direct_claims
import live_card_policy
import run_sol_analysis as sol
from test_composition_contract import finding, packet
from test_live_card_policy import report
from written_ontology import term_policy as policy


class ReviewedTerms(TestCase):
    def test_only_exact_names_in_the_approved_scope(self):
        for row in policy.POLICY["exclusions"]:
            for name in (row["label"], *row["aliases"]):
                self.assertTrue(policy.excluded(row["scope"], name))
        for name in ("ＰＯＰ", "  pop   Music ", "Soundtracks", "Soundtrack (原聲配樂)",
                     {"english": "Pop", "original": "流行樂"}, {"unit": "genre", "term": "OST"}):
            self.assertTrue(policy.excluded("musicGenre", name))
        for name in ("K-pop", "J-pop", "Mandopop", "Indie pop", "Anime soundtracks", "Pop/Rock", "Music"):
            self.assertFalse(policy.excluded("musicGenre", name))
        for scope in ("concept", "workGenre"):
            self.assertFalse(policy.excluded(scope, "Pop"))
        self.assertFalse(policy.excluded_finding(dict(type="work", domain="Music", term="Pop"), {}))
        self.assertTrue(policy.excluded_finding(dict(type="concept", domain="Music", term="Pop"), {}))

    def test_topic_shortcut_requires_music_context(self):
        decision = dict(form="topic", subject="Pop")
        self.assertFalse(policy.excluded_finding({"type": "concept"}, decision, ["x"]))
        self.assertTrue(policy.excluded_finding({"type": "concept"}, decision, ["apple_music"]))
        self.assertFalse(policy.excluded_finding({"type": "work"}, decision, ["apple_music"]))

    def test_model_cannot_override_the_list_or_erase_a_shared_witness(self):
        data, _ = packet(report("Pop and K-pop", "Soundtrack", "Pop")["evidence"],
            finding("genre", "Pop", 1), finding("genre", "Soundtrack", 2),
            finding("genre", "K-pop", 1), finding("listened", "Pop", 3))
        original = deepcopy(data)
        result = live_card_policy.select(data, owner="fixture")
        self.assertEqual([result["outcomes"][k] for k in ("c1", "c2")], ["exclude", "exclude"])
        self.assertFalse(result["questions"])
        self.assertEqual(data, original)
        # Even a sealed review that predates the policy gets a fresh projection.
        memories, index = claim_review.project(data, "frozen", ())
        self.assertEqual(set(index), {"e1", "e2", "e3"})
        self.assertEqual({m["term_label"] for m in memories}, {"K-pop", "Pop"})
        self.assertEqual([m["memory_lists"] for m in memories if m["term_label"] == "Pop"],
                         [["Works & franchises"]])
        self.assertEqual(data, original)

    def test_all_excluded_leaves_empty_result_and_retains_evidence(self):
        data, _ = packet(report("Pop")["evidence"], finding("genre", "Pop", 1))
        result = live_card_policy.select(data, owner="fixture")
        self.assertEqual(result["outcomes"], {"c1": "exclude"})
        self.assertEqual(result["questions"], [])
        memories, index = claim_review.project(data, "frozen", ())
        self.assertFalse(memories)
        self.assertEqual(list(index), ["e1"])

    def test_global_instruction_changes_the_model_cache_key(self):
        job = direct_claims.investigation(report("guitar")["evidence"])
        self.assertIn(policy.guidance(), job.prompt())
        original = sol._request_key(job)[0]
        with patch.object(policy, "guidance", return_value="Temporary review fixture"):
            self.assertNotEqual(original, sol._request_key(job)[0])

    def test_registry_matches_bundled_ios_and_sql(self):
        compile_term_policy.compile_policy(policy.REGISTRY, compile_term_policy.SWIFT,
                                           compile_term_policy.MIGRATIONS)

    def test_revisions_are_manual_append_only_and_reversible(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path, swift = root/"test.json", root/"test.swift"
        def generate(*rows, revision=1, write=True):
            path.write_text(json.dumps(dict(revision=revision, exclusions=rows)), encoding="utf-8")
            compile_term_policy.compile_policy(path, swift, root, write=write)
        broad = dict(scope="musicGenre", label="Fictional", reason="too_broad", aliases=[])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            generate(broad, dict(broad, label="  FICTIONAL  "))
        for name in ("*pop", "$policy$", "   "):
            with self.assertRaisesRegex(ValueError, "literal"):
                generate(dict(broad, label=name))
        generate(broad)
        first, = root.glob("*.sql")
        before = first.read_bytes()
        with self.assertRaisesRegex(ValueError, "immutable"):
            generate()
        with self.assertRaisesRegex(ValueError, "Missing migration"):
            generate(revision=2, write=False)
        generate(revision=2)
        self.assertEqual(first.read_bytes(), before)
        self.assertEqual(len(list(root.glob("*.sql"))), 2)
        self.assertNotIn("fictional", swift.read_text())
        with self.assertRaisesRegex(ValueError, "consecutive"):
            generate(broad)
