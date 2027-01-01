"""Offline full worker and real policy tests. No provider credentials or network."""
import json
import os
import re
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import anchor_review as review
import bedrock_provider as bedrock
import nova_profile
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
    return dict(data, sources=["amazon"], source="amazon", kind="source", records=data["records"][1:])


def tap(text, answer):
    return dict(id=review.swipe_receipts.question_id(text), question=text,
                answer=answer, source="amazon", revision="a"*64)


PLAY = "Have you ever tried playing chess?"


class PersonalSources(TestCase):
    """Exercise the exact source and global packet paths without live models."""

    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.enterContext(patch.object(review.prep.shutil, "which", return_value=None))
        self.data, self.archive = fixture.snapshot(1)
        data = self.data
        data.update(pipeline="campus-us-nova-pro", rehearsal_policy=review.REHEARSAL_POLICY, anchors=[])
        stamp = "2025-01-10T12:00:00Z"
        self.rows = {
            "health": ("workout", "Rowing", dict(duration_min="26", device="private-device")),
            "location": ("place", "private-address", dict(city="Madison", region="Wisconsin", country="US",
                                                           district="private-district", latitude="private-coordinate")),
            "apple_music": ("library_song", "Cloud Waltz", {}),
            "music_library": ("library_song", "Sunrise Symphony", {}),
            "apple_podcasts": ("podcast_show", "Outdoor cooking", {}),
            "steam": ("owned_game", "Starship", {}),
            "twitch": ("followed_game", "Outdoor Race", {}),
            "youtube": ("subscription", "Local Crafts", {}),
            "duolingo": ("course", "French", {}),
            **{s: ("event", f"Studio {i}", dict(start=stamp, cal_type="local"))
               for i, s in enumerate(sorted(review.prep.CALENDARS))},
            **{s: ("purchased_product", "Cat toy", {}) for s in review.prep.RETAIL - {"amazon"}},
            **{s: ("viewing", "The Far Horizon", {}) for s in review.prep.VIDEO},
        }
        for name, (kind, label, extra) in self.rows.items():
            data["records"].append(dict(user_id=data["owner"], source=name, data_type=kind,
                                        item_id="current", name=label, extra=extra))
        data["records"].append(dict(user_id=data["owner"], source="health", data_type="age",
                                    item_id="age", name="private-age", extra=dict(birth_year="private-year")))
        self.run_id = str(uuid4())
        data["pages"] = [dict(user_id=data["owner"], run_id=self.run_id, captured_at=stamp,
                              endpoint="authored", items=[
                                  dict(id="private-id", text="Wood carving @private_handle", author_id="private-author"),
                                  dict(withheld=True, text="private-withheld"),
                                  dict(protected=True, text="private-protected"),
                                  dict(removed=True, text="private-removed")])]
        for name in [*self.rows, "twitter"]:
            data["sources"].append(name)
            data["links"].append(dict(user_id=data["owner"], source=name, record_count=1,
                                      connected_at=stamp, last_distilled_at=stamp))
        self.calls = []

    def source(self, name):
        link, = [r for r in self.data["links"] if r["source"] == name]
        body = {k: self.data[k] for k in ("owner", "import", "revision", "pipeline", "rehearsal_policy")}
        if name == "twitter":
            body.update(pages=self.data["pages"], last_distilled_at=link["last_distilled_at"], record_count=1)
        if name == "photos":
            body["photo_sample"] = dict(images=1, counts=dict(woods=1))
        return dict(body, kind="source", source=name, records=[r for r in self.data["records"] if r["source"] == name])

    def read(self, prompt, schema, images, **kwargs):
        lane = "vision" if images else ("extract" if schema == review.CANDIDATES else "anchors")
        scope = nova_profile.GLOBAL_SCOPE if self.global_read else nova_profile.SOURCE_SCOPE
        if not prompt.startswith(scope):
            prompt = scope + prompt
        packet = nova_profile.prepare(lane, prompt, schema)
        data = nova_profile._ledger(packet.prompt)
        if lane == "vision":
            return nova_profile.expand(lane, packet, dict(o=[[r[0], "A red square."] for r in data["evidence"]]))
        records = nova_profile._records(data)
        self.calls.append({r[0] for r in records.values()})
        for private in ("private-", "private_handle", self.run_id, self.data["owner"], self.data["import"]):
            self.assertNotIn(private, packet.prompt)
        if lane == "extract":
            drafts = []
            if data.get("scopes"):
                # Synthetic transport fixture. The first reader must carry a
                # visible subject through the question, never a private value.
                group = data["scopes"][0]
                value = records[group["example"]][2]
                title = value["title"] if isinstance(value, dict) else value.partition(" · ")[0]
                focus = next(w for w in re.findall(r"[^\W\d_]+", title) if review.source_question.terms(w))
                drafts.append(dict(scope=group["id"], intent="extend", focus=focus,
                                   question=f"Do you use {focus} as inspiration for your own projects?"))
            return nova_profile.expand(lane, packet, dict(claims=[], **(dict(contexts=drafts) if drafts else {})))
        findings = []
        if self.global_read:
            for expected in ("Rowing", "Madison", "Wood carving"):
                self.assertIn(expected, packet.prompt)
            did = next(k for k, (s, a, _) in records.items() if s == "chatgpt" and a == "did")
            findings.append(dict(name="playing chess", clue="Played a game", target="activity", diagnostic=[did]))
        contexts = [dict(id=opt["id"], witness=opt["witness"], grounded=True, support=[],
                         meaning=opt["focus"] + " as a subject for creative collaboration", p=50, yes=90, no=15)
                    for opt in data.get("context_options", [])]
        return nova_profile.expand(lane, packet, dict(findings=findings, ambiguity=[],
                                                     **(dict(contexts=contexts) if contexts else {})))

    def test_all_sources_clarify_context_without_inventing_findings(self):
        self.global_read = False
        self.assertEqual(len(review.prep.SUPPORTED), 22)
        self.assertEqual(set(self.data["sources"]), review.prep.SUPPORTED)
        for name in sorted(review.prep.SUPPORTED - {"chatgpt"}):
            with self.subTest(source=name):
                self.calls.clear()
                out = review.generate_source(self.source(name), self.read, lambda: True)
                self.assertEqual(set(out), {"questions", "tree"})
                card, = out["questions"]
                self.assertEqual(card["id"], review.swipe_receipts.question_id(card["question"]))
                self.assertTrue(review.swipe_receipts._hash(card["proposition"]))
                self.assertEqual(out["tree"], dict(id=card["id"], yes=None, no=None, skip=None))
                self.assertTrue(card["question"].endswith("?"))
                self.assertLessEqual(len(card["question"]), 300)
                self.assertNotRegex(card["question"], r"private-|Madison|Studio [0-9]|Waltz|Wood carving|duration_min|photos=")
                self.assertEqual(card["context"]["source"], name)
                self.assertEqual(self.calls, [{name}, {name}])
        self.calls.clear()
        self.global_read = True
        out = profile_job.generate(self.data, self.archive, self.read, lambda: True, lambda _: None)
        self.assertEqual(self.calls, [review.prep.SUPPORTED] * 2)
        self.assertEqual([c["label"] for c in out["claims"]], ["playing chess"])

    def test_source_context_respects_no_and_rejects_invalid_corrections(self):
        self.global_read = False
        data = self.source("amazon")
        first = review.generate_source(data, self.read, lambda: True)
        card, = first["questions"]
        self.assertEqual(review.generate_source(data, self.read, lambda: True), first)
        answer = dict(card, answer="no", revision=data["revision"], source="amazon")
        self.assertEqual(review.generate_source(dict(data, corrections=[answer]), self.read, lambda: True),
                         dict(questions=[], tree=None))
        provider = Mock(side_effect=bedrock.BedrockError("timeout"))
        with self.assertRaises(ValueError):
            review.generate_source(dict(data, corrections=[dict(answer, id="forged")]), provider, lambda: True)
        provider.assert_not_called()

    def test_linked_question_and_context_compete_without_unlinked_claims(self):
        def read(prompt, schema, images, **kwargs):
            lane = "extract" if schema == review.CANDIDATES else "anchors"
            wire = profile_replay._chess_review(dict(text=dict(format=dict(name=lane))), prompt)
            if lane == "extract":
                wire["contexts"] = [dict(scope=1, intent="extend", focus="chess",
                                         question="Do you bring chess to group evenings?")]
            else:
                if not has_link:
                    wire["ambiguity"] = []
                wire["contexts"] = [dict(id=1, witness=1, support=[], grounded=True, meaning="social chess play",
                                         p=50, yes=100, no=0)]
            return wire

        data = self.source("amazon")
        has_link = True
        audit = {}
        result = review.generate_source(data, read, lambda: True, diagnostics=audit)
        text = "Do you bring chess to group evenings?"
        self.assertEqual({q["question"] for q in result["questions"]}, {text, PLAY})
        root = result["tree"]
        self.assertEqual(root["id"], review.swipe_receipts.question_id(text))
        self.assertEqual(root["yes"]["id"], review.swipe_receipts.question_id(PLAY))
        self.assertEqual(len(audit["effects"]), 2)
        self.assertEqual(set(result), {"questions", "tree"})
        has_link = False
        self.assertEqual([q["question"] for q in review.generate_source(
            data, read, lambda: True)["questions"]], [text])

    def test_scope_coverage_ignores_repeated_metadata(self):
        rows = [dict(source="new_source", action="Ordered", date=None, context=f"Yarn · quantity={i}")
                for i in range(10)]
        only, = review.source_question.scopes(rows)
        self.assertEqual(only["distinct"], 1)
        for i, row in enumerate(rows):
            row.update(source="music_library", action="Library track", music=dict(title="Test", artist="Band"),
                       music_activity=dict(plays=i, last_played=f"2025-01-{i+1:02}"))
        self.assertEqual(review.source_question.scopes(rows)[0]["distinct"], 1)
        rows[0]["music"]["title"] = "New track"
        self.assertEqual(review.source_question.scopes(rows)[0]["distinct"], 2)

    def test_never_markup_failure_or_abstention_as_an_answer(self):
        data = self.source("amazon")
        for lane, code in ((1, "timeout"), (1, "extract-contract"), (2, "anchors-format"),
                           (2, "anchors-truncated"), (2, "anchors-deadline"), (1, "anchors-filtered"),
                           (1, "superseded"), (1, "changed-route"), (1, "invalid-input"),
                           (1, "missing-guard"), (1, "access-denied"), (1, "request-limit")):
            with self.subTest(code=code):
                provider = Mock(side_effect=[dict(claims=[])] * (lane - 1) + [bedrock.BedrockError(code)])
                with self.assertRaises(bedrock.BedrockError):
                    review.generate_source(data, provider, lambda: True)
                self.assertEqual(provider.call_count, lane)
        quiet = Mock(side_effect=[dict(claims=[]), dict(terms=[], ambiguity=[])])
        self.assertEqual(review.generate_source(data, quiet, lambda: True), dict(questions=[], tree=None))
        timeout = Mock(side_effect=bedrock.BedrockError("timeout"))
        with self.assertRaises(ValueError):
            review.generate_source(data, timeout, lambda: False)
        self.assertEqual(review.generate_source(dict(data, records=[]), timeout, lambda: True),
                         dict(questions=[], tree=None))
        timeout.assert_not_called()

    def test_expanded_inputs_require_new_authorization(self):
        provider = Mock(side_effect=AssertionError("must not call model"))
        for bad in (None, "campus-nova-rehearsal-95-v1"):
            for source in review.ADDITIONAL_SOURCES:
                with self.assertRaises(ValueError):
                    review.generate_source(dict(self.source(source), rehearsal_policy=bad), provider, lambda: True)
            with self.assertRaises(ValueError):
                profile_job.generate(dict(self.data, rehearsal_policy=bad), self.archive, provider,
                                     lambda: True, lambda _: None)
        for change in (dict(user_id=str(uuid4())), dict(captured_at="2024-01-01T00:00:00Z"),
                       dict(endpoint="private"), dict(items=None)):
            altered = dict(self.data["pages"][0], **change)
            with self.assertRaises(ValueError):
                review.generate_source(dict(self.source("twitter"), pages=[altered]), provider, lambda: True)
        with self.assertRaises(ValueError):
            review.generate_source(dict(self.source("twitter"), pages=[]), provider, lambda: True)
        with self.assertRaises(ValueError):
            review.generate_source(dict(self.source("health"), pages=self.data["pages"]), provider, lambda: True)
        provider.assert_not_called()

    def test_personal_context_is_not_diagnostic(self):
        for src, action, text, label in [
                ("location", "Account location, not a trip", "city=Madison", "visiting Madison"),
                ("health", "Recorded day", "steps=3000", "walking 3000 steps")]:
            self.assertIsNone(nova_profile._claim(dict(name=label, target="activity", diagnostic=[1]),
                                                 {1: (src, action, text)}, preliminary=True))
        for action, text in (("likes", "Wood carving"), ("authored", "Wood carving · Relation=retweeted")):
            _, claim = nova_profile._claim(dict(name="Wood carving", target="activity", diagnostic=[1]),
                                           {1: ("twitter", action, text)}, preliminary=True)
            self.assertEqual(claim["r"], [["targeted", 1]])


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
                review.generate_source(dict(source(), sources=["photos"], source="photos", records=[], photo_sample=sample),
                                       self.provider, lambda: True)
        for data in (dict(source(), sources=["photos"], source="photos", photo_sample=database.ONE_PHOTO),
                     dict(source(), photo_sample=database.ONE_PHOTO)):
            with self.assertRaises(ValueError):
                review.generate_source(data, self.provider, lambda: True)
        self.send.assert_not_called()

    def test_all_photo_counts_reach_both_models(self):
        for images, distinct in ((1, 1), (29, 9), (51, 204), (2897, 1300), (10000, 1)):
            hits, remainder = divmod(images, distinct)
            counts = {f"tag_{i}": max(1, hits + (i < remainder)) for i in range(distinct)}
            sample = dict(images=images, counts=counts)
            data = dict(source(), sources=["photos"], source="photos", records=[], photo_sample=sample)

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
