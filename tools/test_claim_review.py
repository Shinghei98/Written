"""Synthetic full-report publication. No accounts, network or model calls."""
from copy import deepcopy
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import card_delivery as delivery
import claim_review as review
import personality_worker as worker
import run_sol_analysis as sol
import swipe_receipts as receipts
from test_composition_contract import finding, packet
from test_run_sol_analysis import OWNER


class CorrectionTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(sol, "_codex", side_effect=AssertionError("offline only")))

    def shared_title(self):
        title = "Silver Lark"
        evidence = {k:dict(id=k, action=k.title(), event=k, source=s, date="2025-04-01", context=title)
                    for k,s in (("read", "books"), ("watched", "netflix"))}
        self.issue(list(evidence.values()), finding("book", title, 1, role="diagnostic"),
                   finding("screen", title, 2, role="diagnostic"), keys=["read", "watched"])

    def issue(self, evidence, *rows, keys=None):
        self.data, _ = packet(evidence, *rows, keys=keys, snapshot="2025-04-15")
        self.digest = receipts.digest(self.data)
        self.cards, self.view = delivery.sealed(receipts._json(self.data).encode(), self.digest,
            self.enterContext(TemporaryDirectory()), lambda:None, (), owner=OWNER)
        self.assertEqual(len(self.cards), 2)

    def test_reviewed_actions_share_the_title_but_never_the_correction_or_witness(self):
        self.shared_title()
        claims, _, _ = review.inventory(self.data, self.digest, (), review=self.view)
        self.assertEqual(len(claims), 2)
        expected = {"K"+q["_trace"]["ontology"]["proposition"][:32]:q["_trace"]["evidence_ids"]
                    for q in self.cards}
        self.assertEqual({c["id"]:[e["id"] for e in c["evidence"]] for c in claims}, expected)
        self.assertEqual({c["confidence"] for c in claims}, {"tentative"})
        unbound, _, _ = review.inventory(self.data, self.digest, ())
        self.assertEqual(len({c["id"] for c in unbound}), 2)
        self.assertEqual(len({c["term_id"] for c in unbound}), 1)
        self.assertEqual({c["term_action"] for c in unbound}, {"read","watched"})
        self.view["ontology"]["selection_version"] = "written-cards-7"
        self.assertEqual(review.inventory(self.data, self.digest, (), review=self.view)[0], unbound)
        archived = deepcopy(self.data)
        for entry in archived["eligibility"].values():
            del entry["decisions"][0]["memory_term"]
        old, = review.project(archived, receipts.digest(archived), ())[0]
        self.assertEqual(old["id"], review.claim_id(archived["claims"][0]))
        self.assertNotIn("term_action", old)
        del archived["claims"][0]["ontology"]
        mixed, = review.project(archived, receipts.digest(archived), ())[0]
        self.assertNotIn("term_id", mixed)

    def test_enjoyment_cannot_bind_to_play_or_reinterpret_an_untyped_claim(self):
        title = "River Parade"
        evidence = {"a":dict(id="a", action="Played", event="one", source="steam",
                             date="2025-04-01", context=title)}
        self.issue(list(evidence.values()), finding("game", title, 1, enjoyment="targeted"))
        parent, child = self.cards
        self.assertEqual(child["requires_yes"], parent["id"])
        # One game experience may prompt a separate preference. Only a typed
        # relationship with its own matching proposition can receive the edit.
        claims, _, _ = review.inventory(self.data, self.digest, (), review=self.view)
        entry, = claims
        self.assertEqual(entry["id"], "K"+parent["ontology_trace"]["proposition"][:32])
        self.assertNotEqual(entry["id"], "K"+child["ontology_trace"]["proposition"][:32])
        del self.data["claims"][0]["ontology"]
        claims, _, _ = review.inventory(self.data, self.digest, (), review=self.view)
        self.assertEqual(claims[0]["id"], review.claim_id(self.data["claims"][0]))

    def test_only_a_unique_typed_direct_match_can_link_feedback(self):
        self.shared_title()
        for case in ("action", "type", "relationship", "term", "untyped", "ambiguous", "context",
                     "against", "internal", "unselected", "unbound", "receipt"):
            with self.subTest(case=case):
                view = deepcopy(self.view)
                row, = [r for r in view["ontology"]["rows"] if r["action"] == "read"]
                q, = [q for q in view["questions"] if q["id"] == row["question_id"]]
                if case in ("action", "type", "relationship"):
                    row[case] = dict(action="watched", type="activity", relationship="interest")[case]
                elif case == "term":
                    q["subject"] = "Silver Lark II"
                elif case == "untyped":
                    view["ontology"]["rows"].remove(row)
                elif case == "ambiguous":
                    view["questions"].append(q)
                elif case in ("context", "against"):
                    row["diagnosticity"]["roles"]["read"] = case
                elif case == "internal":
                    view["outcomes"]["read"] = "internal"
                elif case == "unselected":
                    row["selected"] = False
                elif case == "unbound":
                    row["direct_ids"] = ["watched"]
                elif case == "receipt":
                    row["receipt_sha256"] = "0"*64
                claims, _, _ = review.inventory(self.data, self.digest, (), review=view)
                self.assertEqual(len(claims), 2)
                reading = self.data["claims"][0]
                detached = review.projected_id(reading, self.data["eligibility"]["read"]["decisions"][0])
                self.assertEqual(claims[0]["id"], detached)
                self.assertNotEqual(detached, "K"+q["ontology_trace"]["proposition"][:32])
                self.assertNotEqual(claims[1]["id"], claims[0]["id"])


class ReviewTests(TestCase):
    def test_confidence_lists_use_only_the_sealed_findings_and_positive_choices(self):
        from test_composition_contract import bound, finding, reviewed_packet
        from sol_wire import encode, decode
        evidence = [dict(id=f"c{i}", source="apple_music", action="Explicit like",
                         context="Avery Field", date="2025-04-01", event=f"track{i}")
                    for i in range(3)]
        proposal = finding("memory_person", "Avery Field", 1, 2, parent="Music")
        def project(facts, row):
            job, result = bound(facts, row)
            self.assertEqual(decode(job, encode(job, {"findings": [row]}))["findings"], [row])
            data, _ = reviewed_packet(job, result)
            item, = review.project(data, "1"*64, ())[0]
            return item
        without = project(evidence, proposal)
        for classification, names in (("performer_composer", ["Composers", "Performers"]),
                                      ("composer", ["Composers"]), ("unknown", ["Other interests"])):
            typed = project(evidence, dict(proposal, list_class=classification))
            self.assertEqual(typed["memory_lists"], names)
            self.assertEqual(typed["evidence_score"], without["evidence_score"])
            self.assertEqual(typed["term_id"], without["term_id"])
            self.assertEqual(typed["evidence"], without["evidence"])
            if classification == "unknown":
                self.assertEqual(typed["receipt"], without["receipt"])
            else:
                self.assertNotEqual(typed["id"], without["id"])
        more = dict(proposal, evidence=[dict(role="targeted", ids=[1, 2, 3])])
        self.assertGreater(project(evidence, more)["evidence_score"], without["evidence_score"])
        repeated = [*evidence[:2], dict(evidence[2], event=evidence[0]["event"])]
        self.assertEqual(project(repeated, more)["evidence_score"], without["evidence_score"])
        context = dict(proposal, evidence=[*proposal["evidence"], dict(role="context", ids=[3])])
        self.assertEqual(project(evidence, context)["evidence_score"], without["evidence_score"])

    def test_works_and_franchises_share_one_display_list(self):
        from test_composition_contract import packet, finding
        evidence = [dict(id="x", source="youtube", action="Liked video", date=None,
                         context="Copper Sky series premiere", event="premiere")]
        for label in ("work", "franchise", "composer"):
            data, _ = packet(evidence, dict(finding("screen", "Copper Sky", 1), list_class=label))
            item, = review.project(data, "2"*64, ())[0]
            self.assertEqual(item["memory_lists"], ["Works & franchises"])
            self.assertEqual(item["kind"], "experience")

    def test_fixed_sections_follow_the_proposition(self):
        from memory_lists import SECTIONS, lists_for
        cases = (
            ("place", "experience", "visited", None, "Travel experiences"),
            ("place", "experience", "lived_in", None, "Other experiences"),
            ("activity", "experience", "tried", "travel_experience", "Travel experiences"),
            ("activity", "experience", "tried", None, "Other experiences"),
            ("place", "interest", "", "travel_experience", "Other interests"),
            ("work", "experience", "watched", None, "Works & franchises"),
            ("work", "interest", "", "franchise", "Works & franchises"),
            ("person", "interest", "", "influencer", "Influencers"),
            ("person", "interest", "", None, "Other interests"),
            ("organization", "interest", "", "influencer", "Other interests"),
            ("concept", "interest", "", "influencer", "Concepts"),
        )
        for kind, relation, action, classification, section in cases:
            with self.subTest(kind=kind, relation=relation, classification=classification):
                tag = dict(type=kind, relationship=relation, action=action)
                self.assertIn(section, SECTIONS.values())
                self.assertEqual(lists_for(tag, classification), [section])

    def setUp(self):
        self.rows = [
            dict(id="r1",source="library",action="saved",date="2026-02",context=" Clay\nforms ",
                 event="one",image_sha256="a"*64,metadata={"address":"PRIVATE"}),
            dict(id="r2",source="calendar",action="booked",date="2026-03-02",context="Stoneware class"),
            dict(id="r3",source="video",action="viewed",date=None,context="test "*123)
        ]
        self.claims = [
            dict(id="c1",label="Ceramics",kind="interest",confidence="supported",reason="Practice.",ids=["r1","r2"]),
            dict(id="c2",label="Pottery workshop",kind="experience",confidence="tentative",reason="Booking.",ids=["r2"]),
            dict(id="c3",label="Watches guides",kind="pattern",confidence="tentative",reason="Viewed.",ids=["r3"])
        ]
        self.report = dict(claims=self.claims,evidence=self.rows,questions=[],model="test")
        self.digest = receipts.digest(self.report)

    def run_review(self, excluded=()):
        return review.inventory(self.report, receipts.digest(self.report), excluded)

    def test_all_ranked_claims_but_only_permitted_fields(self):
        claims, _, withheld = self.run_review()
        self.assertFalse(withheld)
        self.assertEqual([c["kind"] for c in claims], ["interest","experience","other"])
        self.assertNotIn("PRIVATE", json.dumps(claims))
        one, two = claims[0]["evidence"]
        self.assertEqual(one,dict(id=receipts.record(self.rows[0])["id"],source="library",action="saved",
                                  date="2026-02",context="Clay forms"))
        self.assertEqual(two,claims[1]["evidence"][0])
        self.assertEqual(claims[2]["evidence"][0]["date"],"")
        self.assertEqual(len(claims[2]["evidence"][0]["context"]),320)
        self.assertEqual(claims,self.run_review()[0])

    def test_claim_and_question_show_only_cited_report_passages_with_the_original_receipt(self):
        for source in ("chatgpt", "claude", "gemini"):
            row = self.rows[0]
            row.update(source=source, action="Unverified AI interpretation",
                       context="PRIVATE "*80 + "Ceramics might appeal. PRIVATE No class was booked.",
                       observation="Ceramics might appeal.\nNo class was booked.",
                       extraction=dict(model="gpt-6-luna", request="1"*64, response="2"*64))
            ref = receipts.record(row)
            claims, index, _ = self.run_review()
            expected = dict(id=ref["id"], source=source, action=row["action"], date=row["date"],
                            context="Ceramics might appeal. … No class was booked.")
            self.assertEqual(claims[0]["evidence"][0], expected)
            self.assertNotIn("PRIVATE", json.dumps(claims))
            proof = dict(stage="sealed", records=[ref], evidence_ids=[ref["id"]], receipt="b"*64)
            wire = [dict(provenance=proof)]
            self.assertEqual(review.question_evidence([{}], wire, index),
                             [dict(receipt=proof["receipt"], evidence=[expected])])
            # A different source body cannot stand in for the original, even
            # when its excerpts happen to match.
            with self.assertRaisesRegex(ValueError, "Changed review evidence"):
                review.question_evidence([{}], wire, {"r1": dict(row, context=row["context"] + " Changed")})

    def test_full_report_preview_binds_the_entire_attributed_body(self):
        row = self.rows[0]
        row.update(source="chatgpt", action="Unverified AI interpretation",
                   context="An ordinary hobby. "*24 + "Final detail.")
        ref = receipts.record(row)
        claims, index, _ = self.run_review()
        expected = claims[0]["evidence"][0]
        self.assertEqual(expected["action"], row["action"])
        self.assertEqual(expected["context"], row["context"][:319].rstrip()+"…")
        proof = dict(stage="sealed", records=[ref], evidence_ids=[ref["id"]], receipt="b"*64)
        wire = [dict(provenance=proof)]
        self.assertEqual(review.question_evidence([{}], wire, index),
                         [dict(receipt=proof["receipt"], evidence=[expected])])
        with self.assertRaisesRegex(ValueError, "Changed review evidence"):
            review.question_evidence([{}], wire, {"r1": dict(row, context=row["context"] + " Changed")})

    def test_never_fall_back_to_an_unquoted_report_or_display_a_structured_record_id(self):
        row = self.rows[0]
        row.update(source="chatgpt", action="Unverified AI interpretation", context="PRIVATE")
        for bad in (None, "", "unresolved", "Unsupported quote"):
            row["observation"] = bad
            with self.assertRaises(ValueError):
                self.run_review()
        row.update(action="said", context="Clay forms", observation="e01")
        self.assertEqual(self.run_review()[0][0]["evidence"][0]["context"], "Clay forms")

    def test_off_card_claim_preserves_kind_confidence_and_evidence(self):
        view = dict(outcomes={"c1":"internal","c2":"exclude","c3":"ask"}, questions=[],
                    prediction_sha256=self.digest, excluded_evidence_ids=[])
        claims, index, _ = review.inventory(self.report, self.digest, (), review=view)
        self.assertEqual(len(claims), 2)
        self.assertEqual(claims[0]["id"], review.claim_id(self.claims[0]))
        self.assertEqual(claims[0]["kind"], "interest")
        self.assertEqual(claims[0]["confidence"], "supported")
        self.assertNotIn("answer", claims[0])
        self.assertEqual(set(index), {"r1","r2","r3"})
        with self.assertRaises(ValueError):
            review.inventory(self.report, "other", (), review=view)

    def test_legacy_inference_and_linked_details_remain_unconfirmed(self):
        view = dict(outcomes={"c1":"infer","c2":"internal","c3":"ask"},
                    questions=[dict(auto_verify_ids=["c1"], inherit_ids=["c2"])],
                    prediction_sha256=self.digest, excluded_evidence_ids=[])
        claims, _, _ = review.inventory(self.report, self.digest, (), review=view)
        self.assertEqual([c["kind"] for c in claims[:2]], ["interest","experience"])
        self.assertEqual(claims[0]["confidence"], "supported")
        self.assertNotIn("answer", claims[0])
        self.assertEqual([c["confidence"] for c in self.run_review()[0]], ["supported","tentative","tentative"])
        self.assertEqual(self.claims[0]["confidence"], "supported")

    def test_same_claim_after_reordering_has_new_receipt_and_stable_identity(self):
        first = self.run_review()[0][0]
        self.claims.reverse()
        self.claims[-1].update(label="ＣＥＲＡＭＩＣＳ", id="different",ids=["r2"])
        last = self.run_review()[0][-1]
        self.assertEqual(first["id"],last["id"])
        self.assertNotEqual(first["receipt"],last["receipt"])

    def test_same_wording_combines_all_witnesses_but_different_kinds_stay_separate(self):
        self.claims[1]["label"] = "Ceramics"
        self.claims.append(dict(self.claims[0], id="c4", label=" ceramics ", ids=["r2","r3"],
                                confidence="tentative"))
        claims, _, _ = self.run_review()
        self.assertEqual(len(claims),3)
        self.assertEqual(len(claims[0]["evidence"]),3)
        self.assertEqual(claims[0]["confidence"],"supported")
        self.assertNotEqual(claims[0]["id"],claims[1]["id"])

    def test_exclusion_retires_all_mixed_claims_and_reports_the_precise_retired_id(self):
        claims, index, withheld = self.run_review({"r2"})
        self.assertEqual([c["label"] for c in claims],["Watches guides"])
        self.assertNotIn("r2",index)
        self.assertEqual(withheld,[receipts.record(self.rows[1])["id"]])
        with self.assertRaises(ValueError):
            self.run_review({"missing"})

    def test_unbound_or_ambiguous_evidence_aborts(self):
        for ids in [[], ["r1","r1"], ["none"]]:
            self.claims[0]["ids"] = ids
            with self.assertRaises(ValueError):
                self.run_review()
        self.rows.append(dict(self.rows[1]))
        with self.assertRaises(ValueError):
            self.run_review()

    def test_edited_row_cannot_stand_in_for_accepted_receipt(self):
        ref = receipts.record(self.rows[0])
        proof = dict(records=[ref],evidence_ids=[ref["id"]],receipt="b"*64)
        for stage in ("sealed","refresh","preview"):
            wire = [dict(provenance=dict(proof,stage=stage))]
            row = dict(self.rows[0], action="watched")
            cards = [dict(_witnesses={ref["id"]:json.dumps(row)})]
            with self.assertRaises(ValueError):
                review.question_evidence(cards,wire,{"r1":row})

    def test_cards_evidence_and_profile_must_all_be_accepted(self):
        def publish(returns):
            db = Mock()
            db.execute.return_value.fetchone.side_effect = [(ok,) for ok in returns]
            return worker._replace_questions(db,"owner","import","v",[],self.digest,self.run_review())
        self.assertTrue(publish([True,True,True]))
        for returns in ([True,False], [True,True,False]):
            with self.assertRaises(worker.NotReady):
                publish(returns)
