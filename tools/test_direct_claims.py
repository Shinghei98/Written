"""An evidence-bound global investigation on synthetic data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import card_delivery
import direct_claims
import incremental_sol
import run_sol_analysis as sol
import sol_wire as wire
from test_direct_pooling import direct, select
from test_live_card_policy import report


class DirectReaders(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cards = report("Rowing class", "Reserve boat")["evidence"]
        self.job = direct_claims.investigation(self.cards)
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))

    def test_one_read_over_old_panel_size_no_second_request_or_added_support(self):
        session = incremental_sol.Session(self.root, b"fictional secret"*2, ontology=sol.DIRECT)
        raw = dict(findings=[direct("activity", "rowing", 1)[1] for _ in range(8)])
        with patch.object(sol, "_run_codex", return_value=wire.encode(self.job, raw)) as transport:
            first = session.read(self.job, self.root, None)
            self.assertEqual(len(first["items"]), 8)
            self.assertEqual(set(transport.call_args.args[1]["properties"]), {"f"})
            self.assertEqual(session.read(self.job, self.root, None), first)
            self.assertEqual(transport.call_count, 1)
            self.assertFalse(hasattr(session, "on_review"))
            self.assertFalse(hasattr(card_delivery, "preview"))

    def test_bare_object_and_pursuit_share_one_correction_target(self):
        for unit, thing, pursuit in (("instrument","cello","playing cello"),
                                     ("language","Italian","learning Italian"),
                                     ("collecting","stamps","collecting stamps")):
            result = select(report(thing, pursuit), direct(unit, thing, 1), direct("activity", pursuit, 2))
            card, = result["questions"]
            self.assertEqual(card["subject"], pursuit)
            self.assertEqual(card["evidence_ids"], ["e1", "e2"])
            self.assertEqual(result["outcomes"], {"c1":"ask", "c2":"ask"})

    def test_name_cannot_validate_itself_or_block_an_unrelated_subject(self):
        result = select(report("Rowing class", "Unrelated"), direct("activity", "rowing", 1),
                        direct("creator", "Unknown Artist", 2), direct("group", "未確認", 2))
        self.assertEqual([q["subject"] for q in result["questions"]], ["rowing"])

    def test_recording_alone_cannot_support_other_media_actions(self):
        for form in ("game", "screen", "book"):
            job = direct_claims.investigation([
                dict(self.cards[0], source="music_library", action="Saved", context="Orchard House Soundtrack"),
                dict(self.cards[1], source="chatgpt", action="said", context="Finished Orchard House")])
            _, proposal = direct(form, "Orchard House", 1)
            proposal["evidence"][0]["ids"] = [1, 2]
            raw = dict(findings=[proposal])
            finding, = sol._validate(job, raw)["items"]
            self.assertEqual(finding["roles"][job.cards[0]["id"]], "context")
            self.assertNotEqual(finding["roles"][job.cards[1]["id"]], "context")

    def test_out_of_packet_and_wrong_action_rejected(self):
        finding = direct("screen", "Orchard House", 1)[1]
        for role, ids, code in (("targeted", [3], "unknown-id"),
                                ("enjoyment_diagnostic", [1], "invalid-enjoyment")):
            row = dict(finding, evidence=[dict(role=role, ids=ids)])
            result = sol._validate(self.job, dict(findings=[row]))
            self.assertFalse(result["claims"])
            self.assertEqual(result["rejected"], {code: 1})

    def test_action_basis_requires_exact_direct_evidence(self):
        for action, basis in (("Played", "observed"), ("said", "reported"),
                              ("Game in library", "inferred"), ("Unverified AI interpretation", "inferred")):
            card = dict(self.cards[0], action=action)
            if action == "Unverified AI interpretation":
                card.update(source="chatgpt", observation=card["context"])
            packet = direct_claims.investigation([card])
            raw = dict(findings=[direct("game","Orchard House",1,"diagnostic")[1]])
            item, = sol._validate(packet, raw)["items"]
            self.assertEqual(item["annotation"]["basis"], basis)

    def test_literal_typed_work_uses_its_action_when_clue_omitted(self):
        job = self.job
        row = dict(t="interest_work", s=["Uncharted Shore"], r=[["targeted", 1]])
        def item(**changes):
            raw = wire.decode(job, dict(f=[dict(row, **changes)]))
            return sol._validate(job, raw)["items"][0]
        self.assertEqual(item()["claim"]["reason"], "Uncharted Shore (Bookmark)")
        self.assertEqual(item()["form"], "interest_work")
        self.assertEqual(item()["claim"]["ids"], ["e1"])
        for changes in [dict(t="topic"), dict(r=[["indirect", 1]]),
                        dict(r=[["targeted", 1], ["against", 2]])]:
            raw = wire.decode(job, dict(f=[dict(row, **changes), row]))
            result = sol._validate(job, raw)
            self.assertEqual(result["rejected"], {"invalid-finding": 1})
            self.assertEqual([f["slot"] for f in result["items"]], [2])
        self.assertEqual(item(r=[["indirect", 1]], s=["Title", "Possible gift"])["claim"]["reason"],
                         "Possible gift")
