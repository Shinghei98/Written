"""Offline full worker and real policy tests. No provider credentials or network."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import anchor_review as review
import bedrock_provider as bedrock
import profile_job
import profile_replay
import profile_worker
import sol_wire
import test_anchor_sql as database
import test_profile_job as fixture


def ledger(body):
    prompt = json.loads(body)["input"][0]["content"][0]["text"]
    return json.loads(prompt.partition(sol_wire.MARKER)[2])


def source():
    data, _ = fixture.snapshot()
    return dict(data, source="amazon", kind="source", records=data["records"][1:])


def tap(text, answer):
    return dict(id=review.swipe_receipts.question_id(text), question=text,
                answer=answer, source="amazon", revision="a"*64)


PLAY = "Have you ever tried playing chess?"


def simulated(body):
    # The fixtures exercise both the regional and US transports.
    request = json.loads(body)
    wire = profile_replay._chess_review(request, request["input"][0]["content"][0]["text"])
    return fixture.answer(wire)


class Review(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.send = Mock(side_effect=simulated)
        self.provider = bedrock.BedrockProvider(send=self.send)

    def generate(self, taps):
        data, archive = fixture.snapshot()
        return profile_job.generate(dict(data, anchors=taps), archive, self.provider, lambda: True, lambda _: None)

    def test_only_literal_claims_reach_sol_and_no_identifiers(self):
        data = source()

        def reply(body):
            if json.loads(body)["model"] == fixture.LUNA:
                return fixture.answer(dict(claims=[
                    dict(id=1, subject="chess set"), dict(id=1, subject="chess set"),
                    dict(id=7, subject="chess"), dict(id=1, subject="chess champion")]))
            return simulated(body)

        self.send.side_effect = reply
        result = review.generate_source(data, self.provider, lambda: True)
        only, = result["questions"]
        self.assertTrue(review.swipe_receipts._hash(only.pop("proposition")))
        self.assertEqual(only, dict(id=tap(PLAY, "yes")["id"], question=PLAY))
        self.assertIsNone(result["tree"]["yes"])
        first, second = (c.args[0] for c in self.send.call_args_list)
        self.assertEqual([json.loads(b)["model"] for b in (first, second)], [fixture.LUNA, fixture.SOL])
        self.assertEqual(ledger(second)["literal_claims"], [dict(id=1, action="Ordered", subject="chess set")])
        for body in (first, second):
            self.assertEqual({r[1] for r in ledger(body)["evidence"]}, {"amazon"})
            for value in (data["owner"], data["import"], "order-1", data["revision"]):
                self.assertNotIn(value.encode(), body)

    def test_negative_suppresses_only_exact_proposition_skip_is_neutral(self):
        for answer in ("no", "skip", "yes", "favourite"):
            self.send.reset_mock()
            result = self.generate([tap(PLAY, answer)])
            self.assertEqual(result["questions"], [])
            self.assertEqual(result["evidence"], [])
            self.assertEqual(self.send.call_count, 2)
            luna, sol = [ledger(c.args[0]) for c in self.send.call_args_list]
            self.assertNotIn("source_answers", luna)
            self.assertNotIn("false_claims", luna)
            expected = [] if answer in ("skip", "no") else [dict(source="amazon", answer=answer, question=PLAY)]
            self.assertEqual(sol["false_claims"], [dict(question=PLAY, truth=False)] if answer == "no" else [])
            self.assertEqual(sol["source_answers"], expected)
            self.assertEqual(len(result["claims"]), 1 if answer == "no" else 2)
            related, = [c for c in result["claims"] if c["label"] == "studying chess"]
            self.assertEqual(related["confidence"], "tentative")
            self.assertNotIn(PLAY, json.dumps(related))

    def test_false_claim_survives_new_revision_without_becoming_luna_evidence(self):
        data = source()
        card, = review.generate_source(data, self.provider, lambda: True)["questions"]
        correction = dict(tap(PLAY, "no"), proposition=card["proposition"])
        updated = dict(data, revision="d"*64, corrections=[correction])
        result = review.generate_source(updated, self.provider, lambda: True)
        self.assertEqual(result, dict(questions=[], tree=None))
        first, second = [c.args[0] for c in self.send.call_args_list[-2:]]
        self.assertNotIn(PLAY, first.decode())
        self.assertEqual(ledger(second)["false_claims"], [dict(question=PLAY, truth=False)])
        self.assertNotIn(correction["revision"], second.decode())
        self.assertNotIn(correction["proposition"], second.decode())
        with self.assertRaises(ValueError):
            review.generate_source(dict(data, corrections=[dict(correction, source="other")]),
                                   self.provider, lambda: True)
        # No private answer text or identifier ever enters the rendered card.
        self.assertEqual(set(card), {"id", "question", "proposition"})

    def test_global_false_needs_a_verified_receipt_and_overrides_prior_favourite(self):
        data, archive = fixture.snapshot()
        data["anchors"] = []
        def grow():
            return profile_job.generate(data, archive, self.provider, lambda: True, lambda _: None)

        q, = grow()["questions"]
        proof = q["provenance"]
        history = [data["import"], q["id"], q["question"], proof]
        data["global_corrections"] = [history]
        data["prior"] = [[data["import"], q["id"], q["question"], True, proof]]
        result = grow()
        self.assertEqual([c["label"] for c in result["claims"]], ["studying chess"])
        inputs = ledger(self.send.call_args.args[0])
        self.assertEqual(inputs["false_claims"], [dict(question=PLAY, truth=False)])
        self.assertEqual(inputs["prior_confirmations"], [])
        self.assertEqual(result["questions"], [])
        data["prior"] = []
        data["global_corrections"] = [[str(uuid4()), *history[1:]], [*history[:2], "Other?", proof]]
        self.assertEqual(len(grow()["questions"]), 1)
        self.assertEqual(ledger(self.send.call_args.args[0])["false_claims"], [])

    def test_active_negative_survives_wording_change_without_erasing_related_activity(self):
        data, archive = fixture.snapshot()
        data["anchors"] = []
        def grow():
            return profile_job.generate(data, archive, self.provider, lambda: True, lambda _: None)

        q, = grow()["questions"]
        data["corrections"] = [dict(tap("Have you tried chess before?", "no"),
                                    proposition=q["provenance"]["ontology"]["proposition"])]
        result = grow()
        self.assertEqual([c["label"] for c in result["claims"]], ["studying chess"])
        self.assertEqual(result["questions"], [])
        data["corrections"] = []
        self.assertEqual(len(grow()["questions"]), 1)

    def test_mirrored_answers_cannot_double_vote(self):
        for values, expected in ((["yes", "favourite"], ["favourite"]), (["yes", "no"], [])):
            anchors = [dict(tap(PLAY, v), source=s) for v, s in zip(values, ["apple_music", "music_library"])]
            answers, hidden, denied = review._answers(anchors, {"music_library", "apple_music"})
            self.assertEqual([a["answer"] for a in answers], expected)
            self.assertEqual(len(hidden), 1)
            self.assertFalse(denied)

    def test_high_gain_only_global_publication_has_real_receipt(self):
        result = self.generate([])
        self.assertEqual(len(result["claims"]), 2)
        self.assertEqual([c["question"] for c in result["questions"]], [PLAY])
        question, = result["questions"]
        proof = question["provenance"]
        review.swipe_receipts.verify(proof, UUID(result["owner"]), UUID(result["import_id"]),
                                     question["id"], question["question"])
        self.assertEqual(proof["prediction_sha256"], result["digest"])
        self.assertEqual(result["evidence"][0]["receipt"], proof["receipt"])

    def test_no_links_or_broken_handles_yields_no_padding(self):
        def reply(body):
            raw = simulated(body)
            if json.loads(body)["model"] == fixture.SOL:
                wire = json.loads(raw["output"][0]["content"][0]["text"])
                wire["ambiguity"] = estimates
                return fixture.answer(wire)
            return raw

        self.send.side_effect = reply
        for estimates in ([], [dict(id=1, p=50, links=[dict(claim=k, yes=100, no=0) for k in (1,99)])],
                          [dict(id=1, p=101, links=[dict(claim=2, yes=100, no=0)])]):
            result = review.generate_source(source(), self.provider, lambda: True)
            self.assertEqual(result, dict(questions=[], tree=None))

    def test_late_extract_question_and_link_survive_both_model_handoffs(self):
        def reply(body):
            request = json.loads(body)
            prompt = request["input"][0]["content"][0]["text"]
            if request["model"] == fixture.LUNA:
                self.assertNotIn("up to 96", prompt)
                return fixture.answer(dict(claims=[dict(id=1, subject="not in the record")] * 96
                                                 + [dict(id=1, subject="chess set")]))
            self.assertNotIn("at most 16", prompt)
            self.assertNotIn("at most 6 links", prompt)
            self.assertEqual(ledger(body)["literal_claims"], [dict(id=1, action="Ordered", subject="chess set")])
            wire = profile_replay._chess_review(request, prompt)
            # Unbound proposals and self-links earn no credit, but neither
            # should they hide a later grounded question or relationship.
            wire["ambiguity"] = [dict(id=i, p=50, links=[]) for i in range(3, 131)] + [
                dict(id=1, p=50, links=[dict(claim=i, yes=100, no=0) for i in range(3, 19)]
                     + [dict(claim=1, yes=100, no=0), dict(claim=2, yes=90, no=10)])]
            return fixture.answer(wire)

        self.send.side_effect = reply
        card, = review.generate_source(source(), self.provider, lambda: True)["questions"]
        self.assertEqual(card["question"], PLAY)
        self.assertEqual(self.send.call_count, 2)

    def test_highest_gain_can_come_after_all_former_graph_limits(self):
        # The first 128 questions use 256 distinct tentative targets.
        # Only the final question reaches the final four, and only through
        # links past the first 256. It must win both review stages.
        handles = {f"C{i:03}": i for i in range(1, 393)}
        claims = [dict(id=cid, kind="interest", label=f"Topic {i}", confidence="tentative")
                  for cid, i in handles.items()]
        cards = [dict(id=f"Q{i}", question=f"Do you like topic {i}?", claim_ids=[cid],
                      ontology_trace=dict(proposition=f"{i:064x}"))
                 for cid, i in handles.items() if i <= 129]
        outcomes = {cid: "ask" if i <= 129 else "internal" for cid, i in handles.items()}
        estimates = [dict(id=i, p=50, links=[dict(claim=j, yes=90, no=10) for j in (128+2*i, 129+2*i)])
                     for i in range(1, 129)]
        links = [dict(claim=j, yes=50, no=50) for j in range(130, 386)]
        links.extend(dict(claim=j, yes=90, no=10) for j in range(386, 393))
        estimates.append(dict(id=129, p=50, links=links))
        # A paraphrase, a supported claim and a withheld claim cannot
        # inflate the winner's score even when they occur at the end.
        claims[-3]["label"] = claims[-4]["label"]
        claims[-2]["confidence"] = "supported"
        outcomes["C392"] = "hold"
        context = review.ReviewContext(handles, estimates, set(), set(), set())
        args = cards, claims, dict(outcomes=outcomes), context
        plan = review.plan(*args)
        self.assertEqual(len(plan), 129)
        self.assertEqual([edge["claim"] for edge in plan["Q129"]], ["C386", "C387", "C388", "C389"])
        self.assertEqual(review.gain.tree(plan)["id"], "Q129")
        menu = review.shortlist(*args)
        self.assertEqual((len(menu), menu[0]["id"]), (8, "Q129"))
        for edge in links:
            edge.update(yes=90, no=10)
        self.assertEqual(len(review.plan(*args)["Q129"]), 260)

    def test_source_owner_type_and_removal_filters(self):
        for fields in (dict(user_id=str(uuid4())), dict(source="chatgpt"), dict(data_type="pet")):
            data = source()
            data["records"][0].update(fields)
            with self.assertRaises(ValueError):
                review.generate_source(data, self.provider, lambda: True)
        data = source()
        data["records"][0]["extra"]["revoked"] = True
        self.assertEqual(review.generate_source(data, self.provider, lambda: True), dict(questions=[], tree=None))
        self.send.assert_not_called()

    def test_photos_need_only_a_well_formed_frozen_sample(self):
        for sample in database.invalid_photo_samples():
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                review.generate_source(dict(source(), source="photos", records=[], photo_sample=sample),
                                       self.provider, lambda: True)
        for data in (dict(source(), source="photos", photo_sample=database.ONE_PHOTO),
                     dict(source(), photo_sample=database.ONE_PHOTO)):
            with self.assertRaises(ValueError):
                review.generate_source(data, self.provider, lambda: True)
        self.send.assert_not_called()

    def test_all_photo_counts_reach_both_models(self):
        for images, distinct in ((1, 1), (29, 9), (51, 204), (2897, 1300), (10000, 1)):
            hits, remainder = divmod(images, distinct)
            counts = {f"tag_{i}": max(1, hits + (i < remainder)) for i in range(distinct)}
            sample = dict(images=images, counts=counts)
            data = dict(source(), source="photos", records=[], photo_sample=sample)

            def inspect(body):
                rows = ledger(body)["evidence"]
                self.assertEqual(len(rows), distinct)
                self.assertEqual({r[4] for r in rows},
                                 {name.replace("_", " ") + " · photos=" + str(count)
                                  for name, count in counts.items()})
                if json.loads(body)["model"] == fixture.LUNA:
                    return fixture.answer(dict(claims=[]))
                return fixture.answer(dict(terms=[], ambiguity=[]))

            with self.subTest(images=images, distinct=distinct):
                self.send.reset_mock()
                self.send.side_effect = inspect
                result = review.generate_source(data, self.provider, lambda: True)
                self.assertEqual(result, dict(questions=[], tree=None))
                self.assertEqual(self.send.call_count, 2)

    def test_bad_answer_and_wrong_lane_rejected_before_send(self):
        for anchor in (dict(tap(PLAY, "yes"), question="Other"), tap(PLAY, "true"), dict(tap(PLAY, "no"),source="other")):
            with self.assertRaises(ValueError):
                self.generate([anchor])
        for schema, model in ((review.CANDIDATES, review.sol.MODEL),
                              (review.inference_schema(), review.sol.observation_model())):
            with self.assertRaises(bedrock.BedrockError):
                self.provider("bad", schema, (), model=model)
        self.send.assert_not_called()

    def test_withdrawal_between_luna_and_sol(self):
        def guard():
            if self.send.called:
                raise profile_worker.Withdrawn()

        with self.assertRaises(profile_worker.Withdrawn):
            review.generate_source(source(), self.provider, guard)
        self.send.assert_called_once()


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == "campus-us-sol61",
            "offline US-mode PGlite only")
class Handoff(TestCase):
    def test_selected_photo_labels_to_question_without_storage_access(self):
        db = database.AnchorSQL()
        self.addCleanup(db.doCleanups)
        db.setUp()
        db.enable()
        selection = db.inventory()
        db.sql("update private.campus_profile_budget set max_photos=108")
        sample = {"images": 108, "counts": {"board": 1, "chess_set": 2, "landscape": 106}}
        self.assertEqual(db.photos(selection, sample)["state"], "queued")

        def photo_reply(body):
            rows = ledger(body)["evidence"]
            self.assertEqual({r[1] for r in rows}, {"photos"})
            self.assertEqual({r[4] for r in rows},
                             {"board · photos=1", "chess set · photos=2", "landscape · photos=106"})
            self.assertNotIn(selection.encode(), body)
            self.assertNotIn(b"must not be sent", body)
            chess, = [r[0] for r in rows if r[4].startswith("chess set")]
            if json.loads(body)["model"] == fixture.LUNA:
                return fixture.answer(dict(claims=[dict(id=chess, subject="chess set")]))
            self.assertEqual(ledger(body)["literal_claims"], [
                dict(id=chess, action="On-device aggregate image label", subject="chess set")])
            citations = [["indirect", chess]]
            return fixture.answer(dict(terms=[
                dict(n=["playing chess"], c=[dict(k=1, t="activity", s=["Chess records."], r=citations)]),
                dict(n=["studying chess"], c=[dict(k=2, t="activity", s=["Chess equipment."], r=citations)])],
                ambiguity=[dict(id=1, p=50, links=[dict(claim=2, yes=90, no=20)])]))

        send = Mock(side_effect=photo_reply)
        storage = Mock(side_effect=AssertionError("unexpected photo download"))
        result = profile_worker.run_once(db.store, storage, check=lambda **kw: None, take=db.take,
            provider_factory=lambda verify: bedrock.BedrockProvider(verify=verify, send=send))
        self.assertEqual((result["claims"], result["questions"]), (0, 1))
        storage.assert_not_called()
        self.assertEqual([json.loads(c.args[0])["model"] for c in send.call_args_list], [fixture.LUNA, fixture.SOL])
        card = db.status("photos")
        self.assertEqual(card["question"], PLAY)
        self.assertEqual(db.answer(card["run_id"], card["id"], "no")["state"], "complete")
        self.assertEqual(db.corrections()[0]["source"], "photos")

    def test_global_no_and_retraction_across_three_distinct_imports(self):
        db = database.AnchorSQL()
        self.addCleanup(db.doCleanups)
        db.setUp()
        db.enable()
        db.enable_swipes()
        db.sql("update private.campus_profile_routes set jobs_left=3")
        send = Mock(side_effect=profile_replay.send)

        def grow():
            self.assertEqual(db.profile(), "queued")
            result = profile_worker.run_once(
                db.store, lambda owner, ticket: db.app.archive, check=lambda **kw: None, take=db.take,
                provider_factory=lambda verify: bedrock.BedrockProvider(verify=verify, send=send))
            self.assertEqual(result["status"], "complete")
            return result["claims"], result["questions"], ledger(send.call_args.args[0])["false_claims"]

        def reconnect_personality():
            db.app.batch = str(uuid4())
            db.sql("""update public.distilled_records
                         set extra=jsonb_build_object('import_id',$1::text,'provider','chatgpt'),collected_at=now()
                       where data_type='personality_v4'""", [db.app.batch])

        self.assertEqual(grow(), (2, 1, []))
        self.assertTrue(db.swipe("no"))
        correction, = db.corrections()
        self.assertEqual(correction["question"], PLAY)
        reconnect_personality()
        self.assertEqual(grow(), (1, 0, [dict(question=PLAY, truth=False)]))
        self.assertTrue(db.retract(correction["id"]))
        reconnect_personality()
        self.assertEqual(grow(), (2, 1, []))
        self.assertEqual(db.corrections(), [])

    def test_connection_answer_global_and_memories(self):
        db = database.AnchorSQL()
        self.addCleanup(db.doCleanups)
        db.setUp()
        db.enable()
        send = Mock(side_effect=profile_replay.send)
        storage = Mock(return_value=db.app.archive)

        def process():
            return profile_worker.run_once(db.store, storage, check=lambda **kw: None, take=db.take,
                provider_factory=lambda verify: bedrock.BedrockProvider(verify=verify, send=send))

        self.assertEqual(db.request()["state"], "queued")
        result = process()
        self.assertEqual((result["status"], result["questions"], result["claims"]), ("complete", 1, 0))
        storage.assert_not_called()
        current = db.status()
        self.assertEqual(current["question"], PLAY)
        self.assertEqual(db.answer(current["run_id"], current["id"], "no")["state"], "complete")
        self.assertEqual(db.profile(), "queued")
        result = process()
        self.assertEqual((result["status"], result["questions"], result["claims"]), ("complete", 0, 1))
        self.assertEqual(db.app.status(), "complete")
        self.assertEqual(send.call_count, 4)
        self.assertEqual(ledger(send.call_args.args[0])["source_answers"], [])
        self.assertEqual(ledger(send.call_args.args[0])["false_claims"], [dict(question=PLAY, truth=False)])
        rows = db.app.rpc("select payload from api.personality_claim_review($1)", [db.app.batch])["payload"]
        self.assertTrue(rows["ready"])
        self.assertIn("chess", str(rows["items"]))
        self.assertNotIn("playing chess", str(rows["items"]))
