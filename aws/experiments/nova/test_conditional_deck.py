"""One request per installation, independent of topics, ordering and swipe speed."""
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

import anchor_reader
from connected_deck import ConnectionHistory, ConnectedDeck
import sol_anchors as core
from test_anchor_observations import OWNER
from test_dynamic_review import data_from, grant, location
from test_sol_anchors import claim, habit, card, hint


def option(c, detail="pottery", requires=(), **routes):
    return dict(claim=c, kind="extension" if requires else "consolidation",
                witness=c["support"][0], detail=detail, requires=list(requires),
                why="Is this a personal project?", on_yes=[], on_no=[],
                next={k:routes.get(k, []) for k in core.CHOICES})


def deck(*options, related=()):
    return dict(options=list(options), related=list(related), note="No further useful distinction.")


def tap(cursor, choice):
    token, = cursor.offers().values()
    return cursor.answer(token, choice)


def rows():
    return [card(8, context="Pottery book"), card(11, context="Loom for weaving")]


def project():
    first = option(claim(18), yes=[6, 4], favourite=[4, 6], no=[4], skip=[4])
    follow = option(habit(6), requires=[18], **{v:[4] for v in core.CHOICES})
    other = option(claim(4, "Weaving", "experience", "Have you tried weaving?", [2]),
                   "weaving", **{v:[6] for v in core.CHOICES})
    tied = claim(22, "Handmade pottery", "interest", "Do you like handmade pottery?")
    first["on_yes"] = [dict(claim=22, effect="strengthened", why="Participation adds support.")]
    first["on_no"] = [dict(claim=22, effect="weakened", why="No direct practice.")]
    return deck(first, follow, other, related=[tied])


class ConditionalTests(TestCase):
    def setUp(self):
        self.net = self.enterContext(patch.object(anchor_reader, "call", side_effect=AssertionError))
        self.current = Event()
        self.current.set()
        self.history = ConnectionHistory(OWNER, authorize_history=lambda *args:self.current.is_set(),
                                         one_call=True)

    def prepare(self, result, ledger=None):
        read = Mock(return_value=result)
        source = self.enterContext(ConnectedDeck("amazon", read, owner=OWNER,
                                   one_call=True, authorize=self.current.is_set))
        packet = source.prepare(rows() if ledger is None else ledger)
        read.assert_called_once()
        self.net.assert_not_called()
        return source, packet, read

    def test_model_priorities_reconverge_without_spurious_habit_or_second_request(self):
        for ch in core.CHOICES:
            with self.subTest(ch):
                gate, packet, read = self.prepare(project())
                card1 = gate.install(packet)
                card2 = gate.swipe(card1.token, ch)
                self.assertIn("pottery" if ch=="yes" else "weaving", card2.question)
                with self.assertRaises(ValueError):
                    gate.swipe(card1.token, "yes")
                card3 = gate.swipe(card2.token, "yes")
                if ch in ("yes", "favourite"):
                    self.assertIn("weaving" if ch=="yes" else "pottery", card3.question)
                    self.assertIsNone(gate.swipe(card3.token, "no"))
                else:
                    self.assertIsNone(card3)
                result = gate.handoff().review()
                self.assertEqual(result.history[0]["answer"], ch)
                self.assertEqual(result.status.get(22), dict(yes="strengthened", favourite="strengthened",
                                                            no="weakened").get(ch))
                if ch in ("skip", "no"):
                    self.assertNotIn(6, {c["id"] for c in result.claims})
                if ch == "favourite":
                    self.assertEqual(result.status[18],"confirmed favourite")
                read.assert_called_once()

    def test_prior_vote_survives_later_adjustment_and_terminal_update_is_local(self):
        body = project()
        body["options"][2]["on_no"] = [
            dict(claim=n, effect="suspended", why="A competing explanation.") for n in (18,22)]
        gate, payload, read = self.prepare(body)
        q = gate.install(payload)
        for answer in ("yes", "yes", "no"):
            q = gate.swipe(q.token,answer)
        s = gate.handoff().review()
        self.assertEqual(s.status, {18:"confirmed",6:"confirmed",4:"denied",22:"suspended"})
        read.assert_called_once()

    def test_malformed_edges_and_invalid_only_successors_do_not_install(self):
        for failure in ("missing","self","nonexistent","witness","typo","unsafe"):
            data = project()
            first, middle, last = data["options"]
            if failure == "missing":
                del first["next"]["skip"]
            if failure == "self":
                first["next"]["yes"] = [18]
            if failure == "nonexistent":
                middle["requires"] = [100]
            if failure == "witness":
                last["detail"] = "baseball"
            if failure == "typo":
                first["on_yes"][0]["claim"] = 300
            if failure == "unsafe":
                first["on_yes"][0]["why"] = "https://invalid.test"
            with self.subTest(failure):
                gate, p, _ = self.prepare(data)
                self.assertIsNone(p)
                self.assertEqual(gate.state,"failed")
                self.assertIsNone(gate.current())

    def test_explicit_abstention_and_invalid_output_are_distinct(self):
        gate, p, _ = self.prepare(deck())
        self.assertIsNone(p)
        self.assertEqual(gate.state,"empty")
        self.assertFalse(gate.handoff().review().history)
        gate, p, _ = self.prepare(dict(deck(),note=""))
        self.assertEqual(gate.state,"failed")

    def test_renaming_changing_row_order_and_duplicated_claim(self):
        c = claim(90,"Bookbinding","experience","Have you tried bookbinding?",[2])
        incoming = [card(2,context="Clay"),card(7,context="Bookbinding lessons")]
        gate,p,_ = self.prepare(deck(option(c,"Bookbinding"), related=[dict(c,id=7)]), incoming)
        q = gate.install(p)
        self.assertEqual(q.question, c["question"])
        self.assertIsNone(gate.swipe(q.token,"no"))
        self.assertEqual(len(gate.handoff().review().claims),1)
        gate,p,_ = self.prepare(deck(option(c,"Bookbinding")), list(reversed(incoming)))
        self.assertEqual(gate.state, "failed")

    def test_scoped_reader_and_grant_binding(self):
        snap = location()
        c = claim(5, "Nairobi", "context", "Did you visit Nairobi?", form="place")
        self.net.side_effect = None
        self.net.return_value = deck(option(c, "Nairobi")), {}
        for auth in (grant("location", snap, city=True), grant("location", {}, city=True)):
            with ConnectedDeck("location", grant=auth, owner=OWNER, authorize=lambda:True,
                               approved_city="Nairobi", one_call=True) as gate:
                p = gate.prepare(snap)
                if p:
                    gate.swipe(gate.install(p).token,"yes")
                    self.assertEqual(gate.handoff().review().status,{5:"confirmed"})
                else:
                    self.assertEqual(gate.state,"withheld")
        self.net.assert_called_once()

    def prior_sources(self):
        history = self.history
        a = Mock(return_value=project())
        first = history.begin("amazon", a, authorize=lambda:True)
        q = first.install(first.prepare(rows()))
        for ch in ("yes", "no", "skip"):
            q = first.swipe(q.token, ch)
        history.finish(first)
        b = Mock(return_value=deck())
        more = history.begin("youtube", b, authorize=lambda:True)
        self.assertIsNone(more.prepare([card(33,"youtube","Liked video","Pottery glaze")]))
        self.assertEqual(more.state, "empty")
        history.finish(more)
        self.assertEqual([v["answer"] for v in data_from(b.call_args.args[0])["earlier_answers"]],
                         ["yes","no","skip"])
        a.assert_called_once()
        b.assert_called_once()

    def test_personality_exact_prefix_revocation_and_local_answers(self):
        self.prior_sources()
        c = claim(50,"Pottery glaze", "interest","Do you like experimenting with pottery glaze?",
                  [3,1],testimony=[1])
        reader = Mock(return_value=deck(dict(option(c,"glaze"),kind="extension")))
        joint = self.history.personality([hint()],reader)
        self.assertEqual(joint.review().inherited_answers,3)
        pending = joint.record(joint.offers()[50],"skip")
        for ch in core.CHOICES:
            result = tap(joint,ch).review()
            self.assertEqual(len(result.history),4)
            self.assertEqual(result.history[-1]["answer"],ch)
            self.assertFalse(result.queue)
        self.current.clear()
        for method in (joint.review, joint.offers, pending.review, pending.resume):
            with self.assertRaises(PermissionError):
                method()
        reader.assert_called_once()

    def test_global_single_source_cannot_borrow_unrelated_affirmative(self):
        self.prior_sources()
        c = claim(10,"Glaze", "interest","Do you enjoy glaze?",[3],testimony=[1])
        reader = Mock(return_value=deck(dict(option(c,"glaze"),kind="extension")))
        with self.assertRaises(ValueError):
            self.history.personality([hint()], reader)
        reader.assert_called_once()

    def test_no_implicit_retry(self):
        read = Mock(side_effect=TimeoutError())
        gate = self.history.begin("amazon",read,authorize=lambda:True)
        self.assertIsNone(gate.prepare(rows()))
        self.assertEqual(gate.state,"failed")
        read.assert_called_once()

    def test_cannot_smuggle_a_habit_into_later_context_as_an_interest(self):
        wrong = claim(13, "Weaving", "interest", "Do you try weaving each week?", [2])
        gate,p,_ = self.prepare(deck(option(claim()), related=[wrong]))
        q = gate.install(p)
        gate.swipe(q.token, "yes")
        self.assertEqual([c["id"] for c in gate.handoff().review().claims],[1])

    def test_mixed_history_joint_habit_and_separate_consolidation(self):
        self.prior_sources()
        first = claim(8, "Glazing", "experience", "Have you tried glazing pottery?",[3,1])
        follow = claim(15, "Glazing", "habit", "Do you glaze pottery regularly?",[3,1])
        middle = claim(7, "Loom design", "interest", "Do you like loom design?",[2,3])
        body = deck(option(first, "pottery", **{ch:[7] for ch in core.CHOICES}),
                    option(middle, "loom", **{ch:[15] for ch in core.CHOICES}),
                    option(follow, "pottery", requires=[8]))
        start = self.history.personality([hint()],Mock(return_value=body))
        for a in core.CHOICES:
            for b in core.CHOICES:
                state = tap(tap(start,a),b).review()
                if a in ("yes","favourite"):
                    self.assertEqual(state.queue[0]["target"],15)
                    self.assertEqual(state.claims[-1]["testimony"],[4])
                else:
                    self.assertFalse(state.queue)
                    self.assertNotIn(15, {c["id"] for c in state.claims})

    def test_no_pending_or_claim_access_after_replacing_an_import(self):
        first = self.history.begin("amazon", Mock(return_value=project()), authorize=lambda:True)
        card1 = first.install(first.prepare(rows()))
        interview = first._cursor.interview
        item = interview.record(interview.offers()[18],"yes")
        self.history.invalidate_from("amazon")
        for method in (item.review, item.resume, interview.review, interview.offers):
            with self.assertRaises(PermissionError):
                method()
        with self.assertRaises(ValueError):
            first.swipe(card1.token,"yes")
