from __future__ import annotations

import shlex
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from written_ontology.graph import OntologyGraph
from written_ontology.models import CoverageState
from written_ontology.profile_demo import DEFAULT_FIXTURE, load_fixture, run_profile_demo
from written_ontology.profile_inference import (
    InvalidProfileSelection,
    ProfileConnection,
    deterministic_synthesis,
    infer_profile,
)


class ProfileInferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.graph = OntologyGraph.from_seed_dir(DEFAULT_FIXTURE.parents[2] / "ontology")
        cls.records, cls.connections = load_fixture(DEFAULT_FIXTURE)

    def draft(self, records=None, **kwargs):
        return infer_profile(
            self.records if records is None else records,
            kwargs.pop("connections", self.connections),
            self.graph,
            mode=kwargs.pop("mode", "fixture"),
            **kwargs,
        )

    def test_fixture_draft_distinguishes_claim_kinds_and_work_sources(self):
        result = self.draft()
        self.assertEqual(result, self.draft(reversed(self.records)))
        self.assertEqual(result["visibility"], "private_draft")
        self.assertLessEqual(len(result["claims"]), 5)
        self.assertEqual(
            {claim["kind"] for claim in result["claims"]},
            {"self_reported", "observed_behavior", "inference"},
        )
        work = next(claim for claim in result["claims"] if claim["candidate_id"] == "work:early_feedback")
        self.assertEqual(work["supporting_event_count"], 3)
        self.assertEqual(set(work["sources"]), {"user", "fixture_work"})
        by_id = {card["id"]: card for card in result["evidence"]}
        self.assertEqual(
            {by_id[identifier]["action"] for identifier in work["evidence_ids"]},
            {"stated", "discussed", "shared_draft"},
        )

    def test_one_outing_keeps_stable_evidence_id_dates_and_one_vote(self):
        photos = [row for row in self.records if row.action == "photographed"]
        single = self.draft(photos[:1])
        outing = self.draft(photos + [photos[0]] * 50)
        card = outing["evidence"][0]
        self.assertEqual(card["id"], single["evidence"][0]["id"])
        self.assertEqual(card["record_count"], 3)
        self.assertEqual((card["date_start"], card["date_end"]), ("2026-11-05", "2026-11-06"))
        self.assertEqual(outing["claims"][0]["supporting_event_count"], 1)
        self.assertEqual(outing["claims"][0]["cited_event_count"], 1)
        self.assertEqual(outing["claims"][0]["confidence"], "tentative")
        self.assertEqual(outing["claims"][0]["strength"], single["claims"][0]["strength"])

    def test_mirrored_actions_are_visible_without_manufacturing_independent_events(self):
        watched = next(row for row in self.records if row.action == "watched")
        saved = replace(watched, connection_id="photos", action="saved", record_id="mirrored-copy")
        draft = self.draft([watched, saved])
        self.assertEqual({"watched", "saved"}, {card["action"] for card in draft["evidence"]})
        self.assertEqual(draft["claims"][0]["supporting_event_count"], 1)
        self.assertEqual(draft["claims"][0]["cited_event_count"], 1)
        self.assertEqual(draft["claims"][0]["confidence"], "tentative")

    def test_independent_repeats_saturate_and_weaker_signal_reaches_full_draft(self):
        play = next(row for row in self.records if row.action == "recently_played")
        other = next(row for row in self.records if row.action == "photographed")
        plays = [
            replace(play, record_id=f"play-{index}", event_id=f"listening-{index}")
            for index in range(250)
        ]
        strengths = [self.draft(plays[:count])["claims"][0]["strength"] for count in (1, 2, 3, 250)]
        self.assertGreater(strengths[1] - strengths[0], strengths[2] - strengths[1])
        self.assertGreater(strengths[-1], strengths[2])
        self.assertLess(strengths[-1], 1)

        statement = self.records[0]
        strong = [
            replace(statement, signal=signal, record_id=signal, event_id=signal)
            for signal in self.graph.concepts
            if signal.startswith("activity:") and signal != other.signal
        ]
        result = self.draft(plays + strong + [other])
        self.assertEqual(len(result["claims"]), 5)
        photo_claim = next(claim for claim in result["claims"] if claim["confidence"] == "tentative")
        self.assertEqual(photo_claim["candidate_id"], "observed:activity:hiking")
        music = next(claim for claim in result["claims"] if "apple_music" in claim["sources"])
        self.assertEqual(music["supporting_event_count"], 250)
        self.assertLessEqual(len(music["evidence_ids"]), 4)

    def test_ambiguity_and_mixed_choices_are_visible_without_asserting_dislike(self):
        cinema = [row for row in self.records if row.signal == "concept:italian_cinema"]
        mixed = self.draft(cinema)
        self.assertEqual(len(mixed["claims"]), 1)
        claim = mixed["claims"][0]
        self.assertEqual((claim["kind"], claim["confidence"]), ("inference", "tentative"))
        self.assertIn("mixed evidence", claim["text"])
        self.assertEqual(claim["supporting_event_count"], 2)
        self.assertEqual(
            {card["action"]: card["relation"] for card in mixed["evidence"]},
            {"watched": "supports", "saved": "supports", "screenshot": "ambiguous",
             "removed_from_watchlist": "qualifies"},
        )
        ambiguous = self.draft([row for row in cinema if row.relation == "ambiguous"])
        self.assertEqual(ambiguous["claims"][0]["confidence"], "tentative")
        self.assertEqual(ambiguous["claims"][0]["supporting_event_count"], 0)
        only_qualifying = self.draft([row for row in cinema if row.relation == "qualifies"])
        self.assertEqual(only_qualifying["claims"], [])

    def test_full_review_keeps_candidates_outside_the_model_shortlist(self):
        baseline = next(row for row in self.records if row.action == "stated")
        records = list(self.records)
        records.extend(
            replace(baseline, signal=signal, record_id=signal, event_id=signal)
            for signal in self.graph.concepts
            if signal.startswith("activity:")
        )
        delivered = set()

        def decline_summary(request):
            self.assertEqual(len(request["candidates"]), 12)
            delivered.update(claim["candidate_id"] for claim in request["candidates"])
            return {"claims": []}

        result = self.draft(records, model=decline_summary)
        self.assertEqual(result["profile"], "")
        review = {claim["candidate_id"]: claim for claim in result["review_claims"]}
        self.assertTrue(delivered < review.keys())
        evidence = {card["id"] for card in result["evidence"]}
        self.assertEqual(evidence, {identifier for claim in review.values()
                                   for identifier in claim["evidence_ids"]})
        queue = result["swipe_claim_ids"]
        self.assertEqual(set(queue), {identifier for identifier, claim in review.items()
                                     if claim["confidence"] == "tentative"})
        self.assertLess(queue.index("observed:activity:hiking"),
                        queue.index("interest:concept:italian_cinema"))

    def test_valid_evidence_cannot_license_arbitrary_or_misattributed_claims(self):
        def invalid(request, problem):
            selected = deterministic_synthesis(request)
            first, second = selected["claims"][:2]
            if problem == "fabricated":
                first["evidence_ids"] = ["ev_not_delivered"]
            elif problem == "wrong":
                first["evidence_ids"] = second["evidence_ids"]
            elif problem == "unsupported":
                first["candidate_id"] = "unsupported:ancestry"
            elif problem == "prose":
                first["text"] = "An unsupported claim with a genuine evidence ID."
            elif problem == "omit_qualifier":
                mixed = next(claim for claim in selected["claims"] if claim["candidate_id"].startswith("interest:"))
                mixed["evidence_ids"].pop()
            return selected

        for problem in ("fabricated", "wrong", "unsupported", "prose", "omit_qualifier"):
            with self.subTest(problem=problem), self.assertRaises(InvalidProfileSelection):
                self.draft(model=lambda request: invalid(request, problem))

    def test_real_draft_only_uses_eligible_live_records_and_known_safe_concepts(self):
        play = next(row for row in self.records if row.action == "recently_played")
        connections = dict(self.connections)
        for key, source in [
            ("live", "apple_music"), ("restricted", "youtube"), ("live_photo", "apple_photos"),
        ]:
            connections[key] = ProfileConnection(source, "live", CoverageState.USABLE, True)
        connections["denied"] = replace(connections["live"], allow_private_profile=False)
        connections["revoked"] = replace(connections["live"], coverage=CoverageState.REVOKED)
        connections["excluded"] = replace(connections["live"], origin="excluded")
        base = replace(play, connection_id="live", synthetic=False)
        excluded = [
            replace(base, connection_id=key, context="withheld")
            for key in ("restricted", "live_photo", "excluded", "denied", "revoked", "absent", "music")
        ]
        excluded.extend([
            replace(base, synthetic=True, context="withheld"),
            replace(base, action="recommendation", context="withheld"),
            replace(base, signal="identity:italian_ancestry", context="withheld"),
        ])
        result = self.draft([base, *excluded], connections=connections, mode="real")
        self.assertEqual(len(result["evidence"]), 1)
        self.assertEqual(result["evidence"][0]["record_count"], 1)
        self.assertNotIn("withheld", str(result))
        self.assertEqual(result["coverage"]["revoked"], "unknown")
        self.assertEqual(result["coverage"]["excluded"], "unknown")
        self.assertNotIn("absent", result["coverage"])
        self.assertEqual(self.draft(excluded, connections=connections, mode="real")["profile"], "")
        with self.assertRaises(ValueError):
            self.draft([base], connections=connections, mode="real", model=lambda request: {})

    def test_source_local_grant_does_not_create_cross_source_claim(self):
        watched = next(row for row in self.records if row.action == "watched")
        saved = replace(watched, connection_id="photos", action="saved",
                        record_id="saved-film", event_id="later-save")
        connections = {**self.connections, "photos": replace(
            self.connections["photos"], allow_cross_source=False,
        )}
        result = self.draft([watched, saved], connections=connections)
        self.assertEqual(result["claims"][0]["kind"], "observed_behavior")
        self.assertEqual(len(result["claims"][0]["sources"]), 1)

    def test_model_receives_only_eligible_fixture_evidence(self):
        def inspect(request):
            self.assertNotIn("Excluded connection marker", str(request))
            self.assertNotIn("podcasts", str(request))
            self.assertEqual(request["version"], "written_profile_v1")
            received = {record["id"] for record in request["evidence"]}
            for candidate in request["candidates"]:
                self.assertLessEqual(set(candidate["evidence_ids"]), received)
            return {"claims": []}

        result = self.draft(model=inspect)
        self.assertEqual(result["profile"], "")
        self.assertEqual(result["coverage"]["podcasts"], "unknown")

    def test_executable_adapter_can_select_and_reorder_supported_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "selector"
            executable.write_text(
                f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c "
                + shlex.quote(
                    "import json, sys\n"
                    "request = json.load(sys.stdin)\n"
                    "assert request['model'] == 'test-model'\n"
                    "keys = ('candidate_id', 'evidence_ids')\n"
                    "json.dump({'claims': [{key: claim[key] for key in keys} "
                    "for claim in request['candidates'][1::-1]]}, sys.stdout)\n"
                ) + "\n",
                encoding="utf-8",
            )
            executable.chmod(0o700)
            result = run_profile_demo(command=executable, model_name="test-model")
            self.assertEqual(result["model"], "test-model")
            self.assertEqual(
                [claim["candidate_id"] for claim in result["claims"]],
                ["observed:concept:italian_music", "work:early_feedback"],
            )
            # An echoing adapter proves the loader rejects even genuine request
            # data when it is returned in place of the selection protocol.
            executable.write_text("#!/bin/sh\nexec /bin/cat\n", encoding="utf-8")
            with self.assertRaises(InvalidProfileSelection):
                run_profile_demo(command=executable, model_name="test-model")
