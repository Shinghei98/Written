"""Chronological source and Personality handoffs, with invented rows and a scripted reader."""
from copy import deepcopy
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

import anchor_reader
from connected_deck import ConnectedDeck, ConnectionHistory
import dynamic_review
from progressive_review import Background, PERSONALITY
import sol_anchors as core
from test_anchor_observations import OWNER, OTHER, snapshot, workout
from test_dynamic_review import data_from, grant
from test_sol_anchors import card, claim, habit, hint, plan, turn


def offer(c, detail, *, kind="consolidation"):
    result = plan(c, queue=[c["id"]])
    result["anchors"][0].update(witness=c["support"][0], detail=detail, kind=kind)
    return result


def videos():
    return [card(8, "youtube", "Liked video", "Weather radar"),
            card(5, "youtube", "Liked video", "Pottery glazing workshop 2018")]


def source_reader(opening, followup=lambda _: turn()):
    def read(prompt, schema):
        packet = data_from(prompt)
        if "just_asked" in packet:
            return followup(packet)
        return opening(packet)
    return Mock(side_effect=read)


class Progressive(TestCase):
    def setUp(self):
        self.transport = self.enterContext(patch.object(anchor_reader, "call", side_effect=AssertionError))
        self.allowed = Event()
        self.allowed.set()

    def background(self, previous, destination="youtube", *, owner=OWNER):
        return Background(previous, owner=owner, destination=destination,
                          personality=[hint()] if destination == PERSONALITY else None,
                          authorize=lambda *args: self.allowed.is_set())

    def play(self, rows, reader, choice, *, background=None):
        with ConnectedDeck(rows[0]["source"], reader, owner=OWNER, authorize=lambda: True,
                           background=background, workers=2) as deck:
            payload = deck.prepare(rows)
            self.assertIsNotNone(payload, deck.state)
            opening = deck.install(payload)
            self.assertIsNone(deck.swipe(opening.token, choice))
            return deck.handoff()

    def first(self, choice="yes", *, reverse=False, extra="Cobalt underglaze"):
        rows = [card(98, context=extra), card(94, context="Pottery guide 2025")]
        if reverse:
            rows.reverse()
        c = claim(support=[1 if reverse else 2])
        return self.play(rows, source_reader(lambda _: offer(c, "pottery")), choice)

    def test_coordinator_uses_only_committed_prefix_and_cancels_stale_questions(self):
        history = ConnectionHistory(OWNER, authorize_history=lambda *args:self.allowed.is_set())
        rows = [card(context="Pottery book")]
        opening = source_reader(lambda _:offer(claim(), "pottery"))
        first = history.begin("amazon", opening, authorize=lambda:True)
        q = first.install(first.prepare(rows))
        with self.assertRaises(ValueError):
            history.begin("youtube", opening, authorize=lambda:True)
        first.swipe(q.token,"no")
        history.finish(first)
        follow = source_reader(lambda _:offer(claim(subject="Weather", relation="interest",
                              question="Are you interested in weather?"), "weather"))
        second = history.begin("youtube", follow, authorize=lambda:True)
        q = second.install(second.prepare(videos()))
        earlier, = data_from(follow.call_args.args[0])["earlier_answers"]
        self.assertEqual(earlier["answer"],"no")
        history.invalidate_from("amazon")
        with self.assertRaises(ValueError):
            second.swipe(q.token,"yes")
        with self.assertRaises(ValueError):
            history.finish(second)
        third = history.begin("youtube", follow, authorize=lambda:True)
        self.assertIsNotNone(third.prepare(videos()))
        self.assertNotIn("earlier_answers",data_from(follow.call_args.args[0]))
        history.invalidate_from("youtube")

    def test_four_answers_enter_every_branch_as_background_only(self):
        def opening(packet):
            vote, = packet["earlier_answers"]
            if vote["answer"] in ("yes", "favourite"):
                c = dict(habit(), support=[2], testimony=[vote["id"]])
                return offer(c, "pottery", kind="extension")
            if vote["answer"] == "no":
                c = claim(subject="Pottery", relation="interest", form="concept",
                          question="Do you like pottery?", support=[2], testimony=[vote["id"]])
                return offer(c, "pottery")
            c = claim(subject="Weather", relation="interest", form="concept",
                      question="Are you interested in weather?", support=[1])
            return offer(c, "weather")

        for answer, expected, status in (
                ("yes", "Do you regularly make pottery?", "confirmed"),
                ("favourite", "Do you regularly make pottery?", "confirmed favourite"),
                ("no", "Do you like pottery?", "denied"),
                ("skip", "Are you interested in weather?", "unresolved")):
            with self.subTest(answer=answer):
                previous = self.first(answer)
                history = self.background([previous])
                read = source_reader(opening)
                second = self.play(videos(), read, "skip", background=history)
                state = second.review()
                self.assertEqual(state.cards, videos())
                self.assertEqual([a["question"] for a in state.history], [expected])
                self.assertEqual([a["answer"] for a in state.history], ["skip"])
                self.assertEqual(state.claims[0]["testimony"], [] if answer == "skip" else [-1])
                self.assertEqual(read.call_count, 5)
                for call in read.call_args_list:
                    prompt = call.args[0]
                    packet = data_from(prompt)
                    self.assertEqual(packet["records"], core._packet(videos()))
                    prior, = packet["earlier_answers"]
                    self.assertEqual((prior["source"], prior["id"], prior["answer"], prior["support"]),
                                     ("amazon", -1, answer, []))
                    lead, = packet["source_leads"]
                    self.assertEqual(lead["actions"], {"Ordered": 2})
                    self.assertEqual(lead["claims"][0]["assessment"], status)
                    self.assertNotIn("Cobalt underglaze", prompt)
                    self.assertNotIn("Pottery guide 2025", prompt)
                    self.assertNotIn(OWNER, prompt)
                    self.assertNotIn("local-private-", prompt)
                self.assertEqual(previous.review().history[0]["answer"], answer)
        self.transport.assert_not_called()

    def test_combined_reindexes_evidence_counterevidence_and_both_testimony_namespaces(self):
        def opening(_):
            return offer(dict(habit(), support=[2], against=[1], testimony=[-1]),
                         "pottery", kind="extension")

        def update(packet):
            if packet["testimony"][0]["answer"] != "yes":
                return turn()
            return turn(claim(3, subject="Glazing", relation="interest", support=[2],
                              question="Do you enjoy glazing?", testimony=[-1, 1]))

        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                first = self.first("favourite", reverse=reverse)
                second = self.play(videos(), source_reader(opening, update), "yes",
                                   background=self.background([first]))
                shared = self.background([first, second], PERSONALITY)
                n = 1 if reverse else 2
                question = claim(subject="Ceramic glaze", relation="interest", form="concept",
                                 question="Are you interested in pottery glaze?", support=[n, 4],
                                 testimony=[1, 2])
                read = Mock(side_effect=[offer(question, "pottery", kind="extension"), turn()])
                combined = shared.combined([hint()], read, limit=1)
                data = data_from(read.call_args.args[0])
                self.assertNotIn("earlier_answers", data)
                cards = first.review().cards + videos() + [hint()]
                self.assertEqual(data["records"], core._packet(cards))
                self.assertIn("Cobalt underglaze", str(data["records"]))
                self.assertEqual([(a["id"], a["answer"], a["support"]) for a in data["testimony"]],
                                 [(1, "favourite", [n]), (2, "yes", [4])])
                self.assertEqual([(c["support"], c["against"], c["testimony"])
                                  for c in data["source_leads"]],
                                 [([n], [], []), ([4], [3], [1]), ([4], [], [1, 2])])
                self.assertEqual(second.review().claims[-1]["testimony"], [-1, 1])
                answered = combined.answer(combined.offers()[1], "no").review()
                self.assertEqual(answered.inherited_answers, 2)
                self.assertEqual([a["id"] for a in answered.history], [1, 2, 3])
                self.assertFalse(answered.queue)
                self.assertEqual(data_from(read.call_args.args[0])["records"], data["records"])

    def test_unrelated_activity_denial_or_skip_cannot_unlock_a_habit(self):
        for prior, name in (("yes", "rowing"), ("favourite", "rowing"),
                            ("no", "pottery"), ("skip", "pottery")):
            with self.subTest(prior=prior, name=name):
                history = self.background([self.first(prior)])
                c = dict(habit(), testimony=[-1])
                if name == "rowing":
                    c.update(subject="Rowing", question="Do you regularly go rowing?")
                rows = [card(7, "youtube", "Liked video", name + " workshop")]
                read = source_reader(lambda _: offer(c, name, kind="extension"))
                with self.assertRaises(ValueError):
                    dynamic_review.open_review(rows, read, scoped=False, owner=OWNER, background=history)

    def test_abstention_gives_authorized_background_but_no_citable_rows(self):
        earlier = [card(41, context="Compass"), card(19, context="Pollen atlas")]
        abstain = Mock(return_value=dict(claims=[], anchors=[], note="Unclear use."))
        with ConnectedDeck("amazon", abstain, owner=OWNER, authorize=lambda: True) as deck:
            self.assertIsNone(deck.prepare(earlier))
            self.assertEqual(deck.state, "empty")
            first = deck.handoff()
        history = self.background([first])
        rows = videos()[:1]
        # Prior row 1 collides numerically with the new row 1. A second prior
        # row has no such collision. Neither can establish the current witness.
        def interest(subject, n):
            c = claim(subject=subject, relation="interest", form="concept", support=[n],
                      question=f"Do you like {subject}?")
            return offer(c, subject)
        read = Mock(side_effect=[interest("compass", 1), interest("pollen", 2), interest("weather", 1)])
        current = dynamic_review.open_review(rows, read, scoped=False, owner=OWNER, background=history)
        self.assertEqual(read.call_count, 3)
        self.assertEqual([c["subject"] for c in current.review().claims], ["weather"])
        for call in read.call_args_list:
            packet = data_from(call.args[0])
            self.assertEqual(packet["records"], core._packet(rows))
            self.assertEqual(packet["earlier_answers"], [])
            lead, = packet["source_leads"]
            self.assertEqual(lead["claims"], [])
            self.assertIn("Compass", str(lead["observations"]))
            self.assertIn("Pollen atlas", str(lead["observations"]))
        self.allowed.clear()
        with self.assertRaises(ValueError):
            dynamic_review.open_review(rows, read, scoped=False, owner=OWNER, background=history)
        self.assertEqual(read.call_count, 3)

    def test_third_source_can_reference_second_prior_vote_without_using_first(self):
        first = self.first("skip")
        weather = claim(subject="Weather", relation="interest", form="concept",
                        question="Are you interested in weather?")
        second = self.play(videos(), source_reader(lambda _: offer(weather, "weather")), "yes",
                           background=self.background([first]))
        rows = [card(16, "twitch", "Followed channel", "Storm chasing")]
        c = claim(subject="Storm chasing", relation="interest", form="concept", testimony=[-2],
                  logic="Interest in weather may extend to storm chasing.",
                  question="Are you interested in storm chasing?")
        read = source_reader(lambda _: offer(c, "storm chasing", kind="extension"))
        third = self.play(rows, read, "no", background=self.background([first, second], "twitch"))
        for call in read.call_args_list:
            packet = data_from(call.args[0])
            self.assertEqual(packet["records"], core._packet(rows))
            self.assertEqual([(a["id"], a["answer"]) for a in packet["earlier_answers"]],
                             [(-1, "skip"), (-2, "yes")])
        combined = self.background([first, second, third], PERSONALITY)
        abstain = Mock(return_value=dict(claims=[], anchors=[], note="No further question."))
        combined.combined([hint()], abstain)
        packet = data_from(abstain.call_args.args[0])
        self.assertEqual([a["answer"] for a in packet["testimony"]], ["skip", "yes", "no"])
        self.assertEqual(packet["source_leads"][-1]["testimony"], [2])
        self.assertEqual(packet["source_leads"][-1]["support"], [5])

    def test_irrelevant_prior_yes_cannot_unlock_an_unrelated_interest(self):
        history = self.background([self.first("yes")])
        c = claim(subject="Weather", relation="interest", form="concept", testimony=[-1],
                  logic="A radar recording might reflect an interest in weather.",
                  question="Are you interested in weather?")
        read = source_reader(lambda _: offer(c, "weather", kind="extension"))
        with self.assertRaises(ValueError):
            dynamic_review.open_review(videos(), read, scoped=False, owner=OWNER, background=history)

    def test_no_repeats_or_prior_rows_as_evidence_even_on_regeneration(self):
        history = self.background([self.first("skip")])
        rows = [videos()[1]]
        for invalid in (claim(), dict(habit(), testimony=[-1]),
                        claim(subject="Pottery", question="Do you collect pottery?", relation="interest",
                              support=[1, 2]), claim(subject="Pottery", question="Do you collect pottery?",
                                                     relation="interest", testimony=[-1])):
            read = source_reader(lambda _: offer(invalid, "pottery"))
            with self.assertRaises(ValueError):
                dynamic_review.open_review(rows, read, scoped=False, owner=OWNER, background=history)
            for call in read.call_args_list:
                self.assertEqual(data_from(call.args[0])["records"], core._packet(rows))

    def test_order_revision_and_owner_are_bound_even_if_summaries_match(self):
        first = self.first()
        background = self.background([first])
        second = self.play(videos(), source_reader(lambda _: offer(dict(habit(), support=[2],
                           testimony=[-1]), "pottery", kind="extension")), "skip", background=background)
        self.assertEqual(second.review().prefix_revision, background.revision)
        for previous in ([first, first], [second], [second, first], [self.first("no"), second],
                         [self.first(extra="Graphite pencils"), second]):
            with self.assertRaises(ValueError):
                self.background(previous, PERSONALITY)
        with self.assertRaises(ValueError):
            self.background([first], owner=OTHER)
        with self.assertRaises(ValueError):
            self.background([first], "amazon")
        self.assertFalse(background.permits(OTHER, "youtube"))
        self.assertFalse(background.permits(OWNER, "steam"))
        pin = (OWNER, "youtube", background.revision)
        replacement = Background([self.first(extra="Graphite pencils")], owner=OWNER,
                                 destination="youtube", authorize=lambda *scope: scope == pin)
        self.assertNotEqual(replacement.revision, background.revision)
        self.assertFalse(replacement.permits(OWNER, "youtube"))

    def test_background_and_new_calendar_grant_are_independently_required(self):
        first = self.first("no")
        history = self.background([first], "google_calendar")
        rows = [card(23, "google_calendar", "Scheduled entry", "Balloon festival")]
        authorized = grant("google_calendar", rows, terms=True)
        def model(prompt, schema, **kwargs):
            packet = data_from(prompt)
            if packet["testimony"]:
                return turn(), {}
            c = claim(subject="Balloon festival", question="Did you attend the balloon festival?",
                      form="event", relation="context")
            return offer(c, "balloon festival"), {}
        self.transport.side_effect = model
        for owner, credential, valid, status in ((OTHER, authorized, True, "revoked"),
                                                (OWNER, None, True, "withheld"),
                                                (OWNER, authorized, False, "revoked"),
                                                (OWNER, authorized, True, "prepared")):
            with self.subTest(owner=owner, valid=valid, expected=status):
                self.allowed.set() if valid else self.allowed.clear()
                with ConnectedDeck("google_calendar", grant=credential, owner=owner,
                                   calendar_terms=True, background=history, authorize=lambda: True) as deck:
                    payload = deck.prepare(rows)
                    self.assertEqual(deck.state, status)
                    if status != "prepared":
                        self.transport.assert_not_called()
                        self.assertIsNone(payload)
                        continue
                    q = deck.install(payload)
                    self.assertIsNone(deck.swipe(q.token, "yes"))
                    second = deck.handoff()
        for call in self.transport.call_args_list:
            packet = data_from(call.args[0])
            self.assertIn("Balloon festival", str(packet["records"]))
            self.assertNotIn("Pottery", str(packet["records"]))
            self.assertEqual(packet["earlier_answers"][0]["answer"], "no")
        read = Mock(return_value=dict(claims=[], anchors=[], note="No useful cross-source check."))
        with self.assertRaises(ValueError):
            core.after_personality([first, second], [hint()], read)
        read.assert_not_called()
        joint = self.background([first, second], PERSONALITY).combined([hint()], read)
        self.assertEqual(core.context_scope(joint.review(), 2), (rows[0]["id"],))

    def test_new_personality_requires_fresh_permission_before_read(self):
        first = self.first()
        original = [hint()]
        updated = deepcopy(original)
        updated[0]["context"] = "Navigation"
        shared = self.background([first], PERSONALITY)
        with self.assertRaises(ValueError):
            Background([first], owner=OWNER, destination=PERSONALITY, authorize=lambda *_: True)
        with self.assertRaises(ValueError):
            Background([first], owner=OWNER, destination="youtube", personality=original,
                       authorize=lambda *_: True)
        changed = Background([first], owner=OWNER, destination=PERSONALITY, personality=updated,
                             authorize=lambda o, d, r: r == shared.revision)
        self.assertNotEqual(shared.revision, changed.revision)
        read = Mock(side_effect=AssertionError)
        with self.assertRaises(ValueError):
            shared.combined(updated, read)
        with self.assertRaises(PermissionError):
            changed.combined(updated, read)
        with self.assertRaises(ValueError):
            core.after_personality([first], original, read)
        read.assert_not_called()

    def test_late_revocation_blocks_source_publication_and_combined_turns(self):
        first = self.first()
        history = self.background([first])
        def revoke(_):
            self.allowed.clear()
            return offer(dict(habit(), support=[2], testimony=[-1]), "pottery", kind="extension")
        read = source_reader(revoke)
        with ConnectedDeck("youtube", read, owner=OWNER, authorize=lambda: True,
                           background=history) as deck:
            self.assertIsNone(deck.prepare(videos()))
            self.assertEqual(deck.state, "revoked")
        self.assertEqual(read.call_count, 1)
        self.allowed.set()
        shared = self.background([first], PERSONALITY)
        with self.assertRaises(ValueError):
            shared.combined([], read)
        with self.assertRaises(PermissionError):
            history.combined([hint()], read)
        with self.assertRaises(PermissionError):
            shared.combined([hint()], read)
        self.assertEqual(read.call_count, 2)
        with self.assertRaises(PermissionError):
            shared.combined([hint()], read)
        self.assertEqual(read.call_count, 2)

    def test_fitness_neither_receives_nor_contributes_background(self):
        first = self.first()
        with self.assertRaises(ValueError):
            self.background([first], "health")
        with self.assertRaises(ValueError):
            ConnectedDeck("health", owner=OWNER, authorize=lambda: True, background=self.background([first]))
        rows = snapshot("health", [workout("row", "2024-01-02T07:00:00Z", 20, activity_type="rowing")])
        self.transport.side_effect = None
        self.transport.return_value = (dict(claims=[], anchors=[], note="No unresolved question."), {})
        with ConnectedDeck("health", owner=OWNER, grant=grant("health", rows),
                           authorize=lambda: True) as deck:
            self.assertIsNone(deck.prepare(rows))
            self.assertEqual(deck.state, "empty")
            fitness = deck.handoff()
        for destination in ("youtube", PERSONALITY):
            with self.assertRaises(ValueError):
                self.background([fitness], destination)
