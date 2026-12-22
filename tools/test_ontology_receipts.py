"""Synthetic private swipe history. No model, database or participant access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import card_delivery
import swipe_feedback as sf
import swipe_receipts as sr
from test_live_card_policy import report
from test_composition_contract import finding, packet
from test_swipe_feedback import OWNER, IMPORT, REV, database, example, permission, response
from written_ontology.v1 import VERSION, cards, scoring


def issuance():
    q, raw, deck = example()
    prediction = deck["prediction_sha256"]
    trace = sr.final_traces(raw, prediction, deck, stage="refresh")[q["id"]]
    trace.update(selection="written-card-policy-v1",
                 policy=dict(policy_version="written-card-policy-v1", category="topic"),
                 dimensions=dict.fromkeys(sf.learning.DIMENSIONS, "medium"))
    info = dict(ontology_version=VERSION, scoring_version=scoring.POLICY, selection_version=cards.POLICY,
                weights_sha256="1"*64, proposition="2"*64, receipt_sha256="3"*64, score_sha256="4"*64,
                as_of="2026-01-01", support="41.2000", importance="52.4000",
                episodes=3, direct_episodes=1, selected=True, decision="ready")
    return q, trace, info


class OntologyReceipts(TestCase):
    def test_database_and_worker_use_the_same_selection_generation(self):
        migrations = Path(sr.__file__).parents[1] / "supabase" / "migrations"
        sql = (migrations / "0528_subject_identity_cards.sql").read_text()
        self.assertIn(f"select '{cards.POLICY}'::text", sql)
        self.assertNotIn("delete from", sql.lower())
        previous = (migrations / "0525_two_stage_investigation.sql").read_text()
        self.assertIn("q.answer is null and q.neutral_at is null", previous)

    def test_implementation_includes_full_selector_extraction_and_scoring(self):
        original = Path.read_bytes
        package = Path(cards.__file__).parent
        tools = Path(sr.__file__).parent
        paths = [tools/"ontology_deck.py", tools/"live_card_policy.py", tools/"run_sol_analysis.py", tools/"sol_wire.py",
                 tools/"direct_claims.py", tools/"music_works.py", tools/"music_dictionary.py", tools/"incremental_sol.py", package.parent/"observation_rows.py",
                 package.parent/"sol_recall.py", package.parent/"model_v0"/"scoring.py",
                 sr.WEIGHTS_FILE, *(path for path in package.rglob("*.py")
                    if path.name not in {"evaluation.py","pseudoalignment.py","claim_regions.py","__main__.py"})]
        baseline = sr._implementation()
        for path in paths:
            with self.subTest(path=path), patch.object(
                    Path, "read_bytes", lambda p: original(p) + (b"\n" if p == path else b"")):
                self.assertNotEqual(sr._implementation(), baseline)

    def test_sealed_decisions_match_history_after_an_explicit_correction(self):
        data = report("Pottery workshop", "Pottery wheel")
        for row in data["evidence"]:
            row.update(source="photos", action="Saved", event="one workshop")
        data, _ = packet(data["evidence"], finding("activity", "pottery making", 1, 2,
                                                   enjoyment="targeted"), snapshot="2026-01-01")
        raw = sr._json(data).encode()
        pred = sr.sha256(raw).hexdigest()
        with TemporaryDirectory() as cache:
            issued, view = card_delivery.sealed(raw, pred, cache, lambda: None, (), owner=OWNER)
            for question in issued:
                key = question["ontology_trace"]["score_sha256"]
                saved = Path(cache) / ("score-" + key + ".json")
                self.assertEqual(saved.stat().st_mode & 0o077, 0)
                prediction = json.loads(saved.read_bytes())
                self.assertNotIn("Pottery", json.dumps(prediction))
                self.assertAlmostEqual(sum(map(abs, prediction["feature_credit"].values())), 1)
            self.assertEqual(card_delivery.sealed(raw, pred, cache, lambda: None, (), owner=OWNER)[0], issued)
        audit = {r["question_id"]:r for r in view["ontology"]["rows"] if r["selected"]}
        tried, enjoyed = [sr.bind(c, OWNER, IMPORT, REV, pred) for c in issued]
        self.assertEqual(enjoyed["requires_yes"], tried["id"])
        for wire in (tried, enjoyed):
            info = wire["provenance"]["ontology"]
            row = audit[wire["id"]]
            self.assertEqual(info, {k:row[k] for k in info})
            self.assertEqual(info["direct_episodes"], 1)
        self.assertNotEqual(audit[tried["id"]]["proposition"], audit[enjoyed["id"]]["proposition"])
        history = [response(tried), response(enjoyed, day=2), response(enjoyed, "no", day=3, edited=True)]
        labels, _ = sf.collect(database(history), {"p":permission()}, "development")
        self.assertEqual(len(labels), 2)
        by_proof = {label["card"]["evidence"]:sf.learning.target(label, "interest") for label in labels}
        self.assertEqual(by_proof, {tried["provenance"]["receipt"]:None, enjoyed["provenance"]["receipt"]:0})

    def test_new_private_trace_survives_refresh_and_binds_exactly_one_vote(self):
        q, trace, info = issuance()
        card = dict(q, ontology_trace=info, _trace=dict(trace, ontology=info))
        wire = sr.bind(card, OWNER, IMPORT, REV, trace["prediction_sha256"])
        stripped = dict(sr.sq.delivery(card), _trace=card["_trace"])
        self.assertEqual(sr.bind(stripped, OWNER, IMPORT, REV, trace["prediction_sha256"]), wire)
        self.assertEqual(set(sr.sq.delivery(wire)), {"id", "question"})
        self.assertNotIn("ontology", wire)
        self.assertNotIn("ontology_trace", wire)
        proof = json.loads(sr._json(wire["provenance"]))
        self.assertEqual(proof["ontology"], info)
        self.assertNotIn("ontology", proof["policy"])
        self.assertNotIn("fictional record", sr._json(wire))
        accepted = response(dict(wire, provenance=proof))
        labels, _ = sf.collect(database([accepted]), {"p":permission()}, "development")
        vote, = labels
        self.assertEqual(vote["card"]["evidence"], proof["receipt"])
        self.assertEqual(vote["card"]["events"], 1)  # One outing, two photos, graph support elsewhere.
        self.assertNotIn(info["proposition"], sr._json(vote))
        self.assertIsNone(sf.project(accepted, "p", dict(permission(), card_training=False)))
        proof["ontology"]["score_sha256"] = "5"*64
        with self.assertRaises(ValueError):
            sf.project(accepted, "p", permission())

    def test_global_selection_inventory_includes_other_sources_without_citing_them(self):
        rows = [dict(id=source, source=source, action="Saved", context=name, date="2025-04-02", event=source)
                for source, name in (("photos", "Pottery workshop"), ("youtube", "Wheel tutorial"))]
        data, _ = packet(rows, finding("activity", "pottery making", 1))
        with TemporaryDirectory() as root:
            cards, _ = card_delivery.sealed(sr._json(data).encode(), sr.digest(data), root, lambda: None, (), owner=OWNER)
        card, = cards
        wire = sr.bind(card, OWNER, IMPORT, REV, sr.digest(data))
        proof = wire["provenance"]
        self.assertEqual([r["source"] for r in proof["records"]], ["photos"])
        self.assertEqual(proof["inventory_sources"], ["photos", "youtube"])
        self.assertIsNone(sf.project(response(wire), "p", permission()))

    def test_mirrored_library_entry_requires_both_grants_but_counts_once(self):
        row = dict(id="track", source="music_library", action="Library track", date="2025-04-02",
                   context="Coast (From Harbour Road) · North Lights", event="one track",
                   music=dict(title="Coast (From Harbour Road)",artist="North Lights",album="Harbour"))
        row["mirror"] = dict(row, id="cloud", source="apple_music")
        data, _ = packet([row], finding("interest_work", "Harbour Road", 1))
        with TemporaryDirectory() as root:
            cards, _ = card_delivery.sealed(sr._json(data).encode(), sr.digest(data), root, lambda: None, (), owner=OWNER)
        card, = cards
        wire = sr.bind(card, OWNER, IMPORT, REV, sr.digest(data))
        proof = wire["provenance"]
        self.assertEqual(proof["inventory_sources"], ["apple_music", "music_library"])
        self.assertEqual([r["local_id"] for r in proof["records"]], ["track"])
        self.assertEqual(proof["ontology"]["direct_episodes"], 1)
        grant = permission()
        grant["inputs"][REV]["sources"] = ["music_library"]
        self.assertIsNone(sf.project(response(wire), "p", grant))
        grant["inputs"][REV]["sources"].append("apple_music")
        self.assertIsNotNone(sf.project(response(wire), "p", grant))

    def test_unselected_unbound_or_overstated_metadata_is_rejected(self):
        q, trace, info = issuance()
        for invalid in (dict(selected=False), dict(decision="hold"), dict(as_of="2026-02-30"),
                        dict(direct_episodes=2), dict(episodes=0), dict(support=1.0),
                        dict(importance="100.0001"), dict(context="private"), dict(proposition="")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                card = dict(q, _trace=dict(trace, ontology=dict(info, **invalid)))
                sr.bind(card, OWNER, IMPORT, REV, trace["prediction_sha256"])
        for changed in (trace, dict(trace, ontology=dict(info, score_sha256="0"*64))):
            with self.assertRaises(ValueError):
                sr.bind(dict(q, _trace=changed, ontology_trace=info), OWNER, IMPORT, REV, trace["prediction_sha256"])

    def test_pre_ontology_proof_keeps_original_implementation_and_evidence(self):
        q, trace, _ = issuance()
        trace["implementation"] = "b"*64
        wire = sr.bind(dict(q, _trace=trace), OWNER, IMPORT, REV, trace["prediction_sha256"])
        proof = wire["provenance"]
        self.assertNotIn("ontology", proof)
        run, _ = sf.project(response(wire), "p", permission())
        self.assertEqual(run["deck"]["implementation"], trace["implementation"])
        self.assertEqual(run["deck"]["cards"][0]["evidence"], proof["receipt"])
