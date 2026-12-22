"""Offline Stage 4 scenarios. All people, questions and observations are invented."""
from datetime import date
import unittest
from unittest.mock import patch

from written_ontology.v1 import cards, diagnosticity, extraction, links, scoring, Packet, Proposition, Store
from written_ontology.v1.claims import digest


class DeckTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(Store(synthetic=True))

    def deck(self, owner="reader", **kwargs):
        return cards.Deck(self.store, owner, as_of=date(2030, 4, 15), **kwargs)

    def add(self, name, *, kind="concept", domains=(), subtypes=(), action="", token="",
            question=None, owner="reader", **kwargs):
        self.store.register(name, kind, name, domains=domains, subtypes=subtypes, seed=True)
        prop = Proposition(name, "experience", action) if action else Proposition(name, "interest")
        key = token or name
        packet = Packet(owner, "fixture", [dict(id=key, event=key, date="2030-01", source="video",
                        action="Saved to list", context=name, synthetic=self.store.synthetic, owner=owner)],
                        allowed_sources={"video"}, synthetic=self.store.synthetic)
        if question is None:
            question = f"Do you like {name}?"
        if question:
            kwargs.update(question=question, value="Resolve the independent interest or activity.")
        return self.store.record(packet, prop, [key], reason="A synthetic observation.", **kwargs)

    def link(self, a, relation, b):
        with self.store.db:
            links.link(self.store.db, a, relation, b, verified=True)

    def test_only_frozen_schedule_reuses_assessed_receipts(self):
        receipt = self.add("A", readings={"A": "diagnostic"}, confidence="supported")
        self.add("B")
        assessment = diagnosticity.evaluate(self.store.inspect("reader", receipt)["evidence"],
                                            "concept", "interest", readings={"A": "diagnostic"})
        expected = self.deck().schedule()
        deck = self.deck(assessments={receipt: assessment})
        with patch.object(diagnosticity, "evaluate", wraps=diagnosticity.evaluate) as evaluate:
            rows, scores, options = deck.schedule()
            evaluate.assert_called_once()
            self.assertEqual(evaluate.call_args.args[0][0]["id"], "B")
            self.assertEqual((rows, scores, options), expected)
            self.assertEqual(len(options), 2)
            self.assertEqual(assessment["verdict"], "ask")
            evaluate.reset_mock()
            deck.review()
            self.assertEqual(evaluate.call_count, 2)

    def test_frozen_schedule_rejects_mismatches_and_reassesses_revisions(self):
        receipt = self.add("A", readings={"A": "diagnostic"})
        assessment = diagnosticity.evaluate(self.store.inspect("reader", receipt)["evidence"],
                                            "concept", "interest", readings={"A": "diagnostic"})
        for mismatch in (dict(roles={"A": "context"}), dict(verdict="infer"),
                         dict(verdict="insufficient"), dict(scope="detail")):
            with self.assertRaisesRegex(ValueError, "Assessment"):
                self.deck(assessments={receipt: dict(assessment, **mismatch)}).schedule()
        self.add("A", token="later", readings={"later": "context"})
        _, scores, options = self.deck(assessments={receipt: assessment}).schedule()
        self.assertFalse(options)
        self.assertEqual(next(iter(scores.values()))["diagnosticity"]["roles"], {"later": "context"})

    def test_representative_preserves_unanswered_rows_exact_trace_and_corrections(self):
        for name in ("A", "B", "C"):
            self.add(name, kind="person", domains=["Visual arts"])
        deck = self.deck(sample=True)
        card = deck.next_card()
        self.assertEqual(card, deck.next_card())
        self.assertEqual(set(card), {"id", "question"})
        receipt = card["id"]
        shown = self.store.inspect("reader", receipt)
        self.assertEqual(shown["selection"]["policy"], cards.POLICY)
        self.assertEqual(len(shown["selection"]["represented"]), 2)
        self.assertEqual(shown["question"], card["question"])
        trace = scoring.prediction(self.store, "reader", receipt)
        self.assertEqual(digest(trace), shown["selection"]["score"])
        self.assertEqual(trace["contributions"][0]["id"], shown["ids"][0])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM score_traces").fetchone()[0], 1)
        deck.respond(receipt, "true", event_id="tap")
        deck.respond(receipt, "true", event_id="tap")
        with self.assertRaises(ValueError):
            deck.respond(receipt, "false", event_id="tap")
        self.assertTrue(deck.closed)
        self.assertIsNone(self.deck(sample=True).next_card())
        self.assertEqual([r["answer"] for r in deck.review()].count(None), 2)
        # Returning to cold start preserves the answer and releases both unasked peers.
        self.assertEqual(sum(row["ask"] for row in self.deck().review()), 2)
        self.assertEqual(len(list(self.store.examples("reader"))), 1)
        self.assertTrue(scoring.fit(self.store, {"reader": ()}).adjustments)
        self.store.respond("reader", receipt, "withdraw", event_id="undo")
        self.assertFalse(scoring.fit(self.store, {"reader": ()}).adjustments)
        self.assertIsNotNone(self.deck(sample=True).next_card())

    def test_supported_self_reports_and_similar_claims_each_need_an_answer(self):
        for name in ("A", "B", "C"):
            self.add(name, kind="person", domains=["Visual arts"], basis="reported",
                     confidence="supported")
        deck = self.deck()
        shown = set()
        for i, response in enumerate(("true", "false", "neutral")):
            card = deck.next_card()
            shown.add(card["question"])
            deck.respond(card["id"], response, event_id=str(i))
        self.assertEqual(shown, {"Do you like A?", "Do you like B?", "Do you like C?"})
        self.assertIsNone(self.deck().next_card())

    def test_first_check_opens_only_useful_independent_followups(self):
        self.add("Casting", kind="activity", action="tried", token="visit",
                 question="Have you tried casting?")
        self.add("Casting", kind="activity", token="later",
                 requires=[Proposition("Casting", "experience", "tried").key("reader")])
        self.add("A separate subject", confidence="supported")
        deck = self.deck()
        tried = deck.next_card()
        self.assertEqual(tried["question"], "Have you tried casting?")
        deck.respond(tried["id"], "false", event_id="no")
        other = deck.next_card()
        self.assertIn("separate", other["question"])
        deck.respond(other["id"], "neutral", event_id="neutral")
        self.assertTrue(deck.closed)
        self.store.respond("reader", tried["id"], "true", event_id="correct")
        new = self.deck()
        followup = new.next_card()
        self.assertEqual(followup["question"], "Do you like Casting?")
        self.store.respond("reader", tried["id"], "false", event_id="reconsider")
        with self.assertRaisesRegex(ValueError, "Stale"):
            new.respond(followup["id"], "true", event_id="stale")
        self.assertIsNone(new.next_card())

    def test_activity_preference_stands_alone_without_a_participation_question(self):
        self.add("Stargazing", kind="activity", token="guide")
        self.add("Stargazing", kind="activity", action="tried", owner="other")
        deck = self.deck()
        card = deck.next_card()
        self.assertEqual(card["question"], "Do you like Stargazing?")
        self.assertEqual(self.store.inspect("reader", card["id"])["selection"]["prerequisites"], [])
        deck.respond(card["id"], "true", event_id="taste")
        self.assertEqual([r["claim"]["relationship"] for r in deck.review()], ["interest"])
        self.add("Stargazing", kind="activity", action="tried", token="visit",
                 question="Have you gone stargazing?")
        self.assertEqual(self.deck().next_card()["question"], "Have you gone stargazing?")

    def test_review_only_experience_cannot_create_an_implicit_prerequisite(self):
        self.add("Dyeing", kind="activity", action="tried", question="")
        self.add("Dyeing", kind="activity", token="book")
        self.add("Weaving", kind="activity", action="tried", question="")
        self.add("Weaving", kind="activity", token="yarn",
                 requires=[Proposition("Weaving", "experience", "tried").key("reader")])
        self.add("Printing", kind="activity", dimensions={"specificity": "low", "rival": "high"})
        self.assertCountEqual([r["label"] for r in self.deck().review() if r["ask"]],
                              ["Dyeing", "Printing"])

    def test_weak_work_interest_is_reviewable_without_inventing_an_experience(self):
        self.add("Cloudlight", kind="work", subtypes=["Narrative work"],
                 readings={"Cloudlight":"indirect"}, dimensions={"specificity":"low", "rival":"high"})
        track = self.add("A track", kind="work", subtypes=["Musical composition"], action="listened_to",
                         readings={"A track":"diagnostic"})
        self.add("An album", kind="work", subtypes=["Album"])
        self.add("Only context", readings={"Only context":"context"})
        assessment = diagnosticity.evaluate(self.store.inspect("reader", track)["evidence"],
                                            "work", "experience", "listened_to",
                                            readings={"A track":"diagnostic"})
        deck = self.deck(assessments={track: assessment})
        rows, scores, ordered = deck.schedule()
        key, = ordered
        self.assertEqual(rows[key]["label"], "Cloudlight")
        self.assertEqual(rows[key]["claim"]["relationship"], "interest")
        self.assertEqual(scores[key]["diagnosticity"]["strength"], "weak")
        self.assertEqual(ordered[key]["policy"], cards.POLICY)
        card = deck.next_card()
        self.assertEqual(card["question"], "Do you like Cloudlight?")
        self.assertFalse(list(self.store.examples("reader")))
        deck.respond(card["id"], "false", event_id="weak-vote")
        self.assertTrue(scoring.fit(self.store, {"reader": ()}).adjustments)
        self.assertIsNone(deck.next_card())

    def test_policy_revision_cannot_reask_an_answered_proposition(self):
        for name, answer in (("One", "true"), ("Two", "false"), ("Three", "neutral")):
            older = self.add(name, policy="former-policy")
            self.store.respond("reader", older, answer, event_id=name)
            self.add(name, token=name+"-new", readings={name+"-new":"indirect"}, policy=cards.POLICY)
        rows = self.deck().review()
        self.assertCountEqual([r["answer"] for r in rows], ["true", "false", "neutral"])
        self.assertFalse(any(r["ask"] for r in rows))

    def test_late_experience_cannot_invalidate_an_independent_interest(self):
        self.add("Paddling", kind="activity")
        deck = self.deck()
        preference = deck.next_card()
        tried = self.add("Paddling", kind="activity", action="tried", token="trip",
                         question="Have you tried paddling?")
        deck.respond(preference["id"], "true", event_id="taste")
        self.assertEqual(deck.next_card()["question"], "Have you tried paddling?")
        deck.respond(deck.next_card()["id"], "skip", event_id="skip")
        self.assertIsNone(deck.next_card())
        self.store.respond("reader", tried, "neutral", event_id="neutral")
        self.assertIsNone(self.deck().next_card())

    def test_revoking_experience_access_cannot_turn_a_followup_into_a_standalone_card(self):
        self.store = self.enterContext(Store(synthetic=False))
        tried = self.add("Carving", kind="activity", action="tried", token="class",
                         question="Have you tried carving?")
        like = self.add("Carving", kind="activity", token="supplies",
                        requires=[Proposition("Carving", "experience", "tried").key("reader")])
        grants = {self.store.inspect("reader", r)["packet"] for r in (tried, like)}
        deck = self.deck(eligible_packets=grants)
        deck.respond(deck.next_card()["id"], "true", event_id="confirmed")
        pending = deck.next_card()
        grants.remove(self.store.inspect("reader", tried)["packet"])
        with self.assertRaisesRegex(ValueError, "Stale"):
            deck.respond(pending["id"], "true", event_id="stale")
        self.assertIsNone(deck.next_card())

    def test_internal_music_genres_and_musical_groups_never_generate_cards(self):
        for name in ("Genre A", "Genre B"):
            self.add(name, domains=["Music"], subtypes=["Genre"])
        self.add("Ensemble", kind="group", subtypes=["Musical group"], domains=["Visual arts"])
        self.add("Composer and filmmaker", kind="person", domains=["Music", "Film & television"])
        for name in ("Genre A", "Genre B"):
            self.link("Ensemble", "classified_as", name)
        deck = self.deck()
        rows, _, _ = deck.schedule()
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["decision"] for r in rows.values()}, {"review_only"})
        self.assertIsNone(deck.next_card())

    def test_only_reviewed_specialty_after_broader_yes(self):
        self.add("Broad field")
        self.add("Small detail", dimensions={"specificity": "high"}, confidence="supported")
        self.add("Specialty", dimensions={"specificity": "high"}, confidence="tentative",
                 readings={"Specialty": "diagnostic"})
        for name in ("Small detail", "Specialty"):
            self.link(name, "is_a_type_of", "Broad field")
        deck = self.deck()
        first = deck.next_card()
        self.assertIn("Broad field", first["question"])
        deck.respond(first["id"], "true", event_id="yes")
        self.assertIn("Specialty", deck.next_card()["question"])
        self.assertIn("broad_only", {r["decision"] for r in deck.review()})

    def test_stale_chain_does_not_open_later_cards(self):
        a = self.add("A")
        b = self.add("B", kind="person", domains=["Sports"], requires=[Proposition("A", "interest").key("reader")])
        self.add("C", kind="person", domains=["Sports"], requires=[Proposition("B", "interest").key("reader")])
        self.store.respond("reader", a, "true", event_id="a")
        self.store.respond("reader", b, "true", event_id="b")
        self.store.respond("reader", a, "hide", event_id="hide")
        self.assertIsNone(self.deck().next_card())

    def test_review_only_and_skip_late_arrival_neutral_and_new_revision(self):
        self.add("Context", readings={"Context":"context"})
        self.add("Detail", question="")
        self.add("Track", kind="work", subtypes=["Musical composition"], action="listened_to")
        self.add("Unconfirmed pursuit", kind="activity", question="")
        self.add("Only question")
        deck = self.deck()
        item = deck.next_card()
        self.assertIn("Only question", item["question"])
        deck.respond(item["id"], "skip", event_id="skip")
        deck.respond(item["id"], "skip", event_id="skip")
        self.assertFalse(list(self.store.examples("reader")))
        next_open = self.deck()
        card = next_open.next_card()
        next_open.respond(card["id"], "neutral", event_id="neutral")
        self.add("Only question", token="fresh", question="Do you enjoy this subject?")
        self.add("Late")
        self.assertIsNone(next_open.next_card())
        self.assertIn("Late", self.deck().next_card()["question"])
        self.assertIsNone(next(self.store.examples("reader"))["truth"])
        self.assertFalse(scoring.fit(self.store, {"reader": ()}).adjustments)

    def test_detail_remains_tentative_and_independent_evidence_opens_own_card(self):
        field = self.add("Field", subtypes=["Discipline"])
        self.add("Topic", question="", detail_of=field)
        deck = self.deck()
        deck.respond(deck.next_card()["id"], "true", event_id="field")
        self.assertIn("linked_tentative", {r["decision"] for r in deck.review()})
        self.add("Topic", token="article")
        self.assertIn("Topic", self.deck().next_card()["question"])

    def test_diagnostic_singleton_survives_representative_sampling(self):
        for name in ("General", "Specific"):
            self.add(name, domains=["Science & mathematics"],
                     dimensions={"specificity": "high" if name == "Specific" else "medium"})
        self.assertEqual(sum(r["ask"] for r in self.deck(sample=True).review()), 2)

    def test_same_outing_cannot_replace_the_broad_question(self):
        self.add("Field", token="one")
        self.store.register("Specialty", "concept", "Specialty", seed=True)
        packet = Packet("reader", "fixture", [
            dict(id="different", event="one", date="2030-01", source="classes",
                 action="Booking recorded", context="Course", synthetic=True, owner="reader")
        ], allowed_sources={"classes"}, synthetic=True)
        self.store.record(packet, Proposition("Specialty", "interest"), ["different"],
                          reason="Focused coursework", confidence="supported")
        self.link("Specialty", "is_a_type_of", "Field")
        item = self.deck().next_card()
        self.assertIn("Field", item["question"])
        trace = scoring.prediction(self.store, "reader", item["id"])
        self.assertTrue(trace["contributions"][0]["path"])
        self.assertEqual(trace["episodes"], 1)

    def test_late_arrival_can_join_while_active_but_cannot_reopen(self):
        self.add("First")
        deck = self.deck()
        first = deck.next_card()
        self.add("Second")
        deck.respond(first["id"], "false", event_id="one")
        second = deck.next_card()
        self.assertIn("Second", second["question"])
        deck.respond(second["id"], "true", event_id="two")
        self.add("Third")
        self.assertIsNone(deck.next_card())
        self.assertIn("Third", self.deck().next_card()["question"])

    def test_current_authorization_enforced_on_every_swipe(self):
        self.store = self.enterContext(Store(synthetic=False))
        a = self.add("A")
        b = self.add("B", kind="person", domains=["Sports"], requires=[Proposition("A", "interest").key("reader")])
        self.assertEqual(self.deck().review(), [])
        grants = {self.store.inspect("reader", r)["packet"] for r in (a, b)}
        deck = self.deck(eligible_packets=grants)
        deck.respond(deck.next_card()["id"], "true", event_id="first")
        pending = deck.next_card()
        grants.remove(self.store.inspect("reader", a)["packet"])
        with self.assertRaisesRegex(ValueError, "Stale"):
            deck.respond(pending["id"], "true", event_id="second")
        self.assertIsNone(deck.next_card())
        self.assertEqual(self.deck("other", eligible_packets=grants).review(), [])

    def test_stage_two_to_four_bound_question(self):
        self.store.register("t", "concept", "Glass art", seed=True)
        rows = [dict(id="1", owner="reader", synthetic=True, source="classes", event="class",
                     action="Searched", context="Glass art courses")]
        packet = Packet("reader", "fixture", rows, allowed_sources={"classes"}, synthetic=True)
        pool = {"1": dict(label="Glass art", kind="interest", ids=["1"], reason="Course search",
                          confidence="tentative")}
        annotation = dict(id=1, term="Glass art", type="concept", domain="", parent="",
                          relationship="interest", action="", basis="inferred")
        panel = extraction.panel(rows, pool, pool, {"1": dict(target="1")}, [annotation], model="fixture")
        extraction.record_checked(self.store, packet, panel, "1", Proposition("t", "interest"),
            basis="inferred", question="Are you interested in glass art?", value="Resolve a search.")
        self.assertIn("glass art", self.deck().next_card()["question"])
