"""Synthetic direct scheduling. No live model, project or participant data."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import direct_claims
import incremental_sol as inc
import run_sol_analysis as sol


def rows(n, source="steam"):
    return [dict(id=f"{source}-{i}", source=source, action="Saved" if i % 3 else "Played",
                 date=str(date(2022,1,1) + timedelta(days=i)), context=f"Entry {i}", event=None)
            for i in range(n)]


class FirstPackets(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.session = self.fresh()

    def fresh(self):
        return inc.Session(self.root, b"Synthetic partition test", ontology=sol.DIRECT)

    def packets(self, records):
        groups = list(sol._chunks(records))
        self.assertCountEqual([r["id"] for group in groups for r in group], [r["id"] for r in records])
        return groups

    def test_full_source_and_no_artificial_early_sample(self):
        self.assertEqual([len(b) for b in self.packets(rows(120))], [120])
        self.assertEqual([len(b) for b in self.packets(rows(450,"x"))], [420, 30])

    def test_all_connectors_share_one_observation_path(self):
        from prepare_internal_recall import PERSONALITY_PROVIDERS, SUPPORTED
        # These are prepared observations. A structured photo-library label
        # already has text. The actual image path is exercised separately.
        for provider in PERSONALITY_PROVIDERS:
            sources = sorted((SUPPORTED - {"chatgpt"}) | {provider})
            records = [rows(1, source)[0] for source in sources]
            records[sources.index(provider)]["action"] = "said"
            inventory = {r["id"]: r for r in records}
            with TemporaryDirectory() as tmp, patch.object(sol, "_parallel", side_effect=AssertionError("extra extraction")):
                observed = self.session.observe(Path(tmp), inventory)
            job = direct_claims.investigation(list(observed.values()))
            self.assertEqual(job.model, sol.MODEL)
            self.assertEqual(list(job.payload), ["evidence"])
            self.assertEqual([r[1] for r in job.payload["evidence"]], sources)
            self.assertEqual([r[0] for r in job.payload["evidence"]], list(range(1, len(sources)+1)))
            self.assertEqual([r[2:5] for r in job.payload["evidence"]],
                             [[r["action"], r["date"], r["context"]] for r in records])

    def test_structured_sources_require_no_extraction_requests(self):
        records = rows(600, "music_library") + rows(60, "youtube") + rows(5)
        index = {r["id"]: r for r in records}
        with patch.object(sol, "_parallel", side_effect=AssertionError("unnecessary extraction")):
            observed = self.session.observe(self.root, index)
        self.assertEqual(observed, index)
        review = direct_claims.investigation(list(observed.values()))
        self.assertEqual(review.payload["evidence"], sol._rows(records))
        self.assertEqual(len(review.cards), 665)

    def test_single_global_packet_preserves_every_source_row_across_chunk_boundaries(self):
        cards = rows(900) + rows(450, "youtube")
        review = direct_claims.investigation(cards)
        self.assertEqual(review.payload["evidence"], sol._rows(cards))
        self.assertEqual(review.payload["evidence"][-1][0], 1350)
        self.assertEqual(review.task, "fusion")
