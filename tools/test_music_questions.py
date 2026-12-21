from dataclasses import replace
from datetime import date
from unittest import TestCase

import card_learning
from music_questions import Candidate, Session, Strategy, prepare, replay, arrange
from test_music_motivation import track


def candidate(score, role="performer", release="one", area="x"):
    return Candidate(score, role, "Explicit like", frozenset([release]),
                     (area,) if area else (), area)


class MusicQuestions(TestCase):
    def setUp(self):
        self.deck = dict(a=candidate(100), b=candidate(99),
                         c=candidate(98, "composer"), d=candidate(97, "composer", "two", "y"))

    def test_one_projection_for_all_cards(self):
        rows = [track("a", composer="Ridge", genre="Classical"),
                track("b", composer="Ridge", genre="Classical")]
        terms = dict(x=("genre", ["a", "b"]), y=("genre", ["a"]),
                     z=("person", ["b", "a"]), w=("person", ["b"]))
        subjects = dict(x="Style", z="Sky", w=dict(english="Ridge", original=""))
        cards = prepare(rows, terms, subjects, {}, as_of=date(2025, 2, 1))
        self.assertEqual(cards, prepare(rows[::-1], terms, subjects, {}, as_of=date(2025, 2, 1)))
        self.assertEqual(set(cards), set(subjects))
        self.assertEqual(cards["z"].role, "classical.performer")
        self.assertEqual(cards["w"].role, "classical.composer")
        self.assertEqual(cards["z"].genres, ("x", "y"))
        self.assertEqual(cards["z"].area, "x")
        self.assertEqual(len(cards["z"].releases), 1)
        self.assertEqual(cards["x"].role, "genre")

    def test_live_ranking_preserves_other_slots_and_discloses_no_events(self):
        rows = [track("a", album="Private album", genre="Classical"), track("b", album="Rivers", genre="Classical")]
        def q(k, form, label, refs):
            return dict(id=k, form=form, subject=label, evidence_ids=refs,
                        ontology_trace={"as_of":"2025-02-01"})
        deck = [q("w", "solo", "Ridge", ["a"]), q("n","city","City",[]),
                q("z","solo","Sky",["a","b"])]
        arrange(deck, rows, {}, session="this-test", styles={"x":["a"]})
        self.assertEqual(deck[1]["id"], "n")
        self.assertNotIn("music_rank", deck[1])
        first, second = [r["music_rank"] for r in deck if "music_rank" in r]
        self.assertGreaterEqual(first["score"],second["score"])
        self.assertEqual(first["session"], second["session"])
        self.assertEqual(first["strategy"],"overlap")
        self.assertNotIn("Private album",str(first))
        self.assertEqual(len(set(first["releases"]) & set(second["releases"])),1)
        self.assertEqual(first["area"],second["area"])
        self.assertEqual(first["genres"], ["x"])
        self.assertIsInstance(first["score"],int)

    def test_one_start_and_independent_sessions(self):
        first = []
        for strategy, expected in [(Strategy.ACTIVE, "b"), (Strategy.OVERLAP, "c"),
                                   (Strategy.DIVERSE, "c")]:
            run = Session(self.deck, strategy)
            first.append(run.next_card())
            run.swipe("a", "yes")
            self.assertEqual(run.next_card().id, expected)
            self.assertEqual(Session(self.deck, strategy).next_card(), first[0])
        self.assertEqual([p.id for p in first], ["a"] * 3)
        self.assertEqual(first, [first[0]] * 3)

    def test_only_shared_releases_discount_a_confirmed_role(self):
        first = replace(candidate(4), releases=frozenset({"one","two"}))
        separate = candidate(3, release="three")
        partial = replace(candidate(2), releases=frozenset({"two","three"}))
        cards = dict(a=first, b=separate, c=partial, d=replace(partial, area="y"),
                     e=replace(first, role="composer", score=2), f=replace(first, score=1))
        for tag in ("overlap", "diverse"):
            session = Session(cards,tag)
            session.swipe(session.next_card().id, "yes")
            nxt = session.next_card()
            self.assertEqual(nxt.id,"b")
            self.assertEqual(nxt.overlap,0)
            self.assertGreater(nxt.feedback,1)
            self.assertEqual(nxt.priority, separate.score * nxt.feedback)
            for k, expected in (("c",1/6),("d",1/6),("e",0),("f",.5)):
                self.assertAlmostEqual(session._pick(k,cards[k]).overlap, expected)

    def test_missing_release_or_unknown_role_is_not_overlap(self):
        for empty in (replace(candidate(2), releases=frozenset()),
                      candidate(2, role="unknown")):
            trace = replay(dict(a=empty, b=empty),"overlap",lambda _: "yes",limit=2)
            self.assertEqual(trace[1]["overlap"],0)

    def test_negative_and_noncard_are_different_and_neither_confirms(self):
        for response in ("no", "neutral"):
            rows = replay(dict(a=candidate(2), b=candidate(1)), "diverse",
                          lambda _: response, limit=2)
            self.assertEqual(rows[1]["areas"], 0)
            self.assertEqual(rows[1]["overlap"], 0)
            self.assertEqual(rows[1]["covered"], 0)
            prior = card_learning.scope_prior({response: 1})
            self.assertEqual(prior["interest"], .5 if response == "neutral" else .4)
            self.assertEqual(prior["non_neutral"], .4 if response == "neutral" else .6)
            self.assertEqual(prior, card_learning.scope_priors([("a", "b", response)])["a", "b"])

    def test_unknown_style_does_not_create_coverage(self):
        rows = replay(dict(a=candidate(1, area="")), "diverse", lambda _: "yes", limit=1)
        self.assertEqual(rows[0]["areas"], 0)

    def test_defer_without_consuming_or_labeling(self):
        run = Session(self.deck, "overlap")
        self.assertIsNone(run.next_card(alternative=101))
        with self.assertRaises(ValueError):
            run.swipe("a", "no")
        self.assertEqual(run.next_card(alternative=100), Session(self.deck, "overlap").next_card())
        self.assertEqual(len(run.remaining), 4)
        for invalid in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                run.next_card(alternative=invalid)
        self.assertEqual(replay(self.deck, "active", self.fail, limit=3, alternative=101), [])

    def test_only_the_displayed_card_can_be_answered_once(self):
        run = Session(self.deck, "active")
        with self.assertRaises(ValueError):
            run.swipe("a", "yes")
        run.next_card()
        for key, response in [("b", "yes"), ("a", "skip")]:
            with self.assertRaises(ValueError):
                run.swipe(key, response)
        run.swipe("a", "no")
        with self.assertRaises(ValueError):
            run.swipe("a", "yes")

    def test_future_answers_and_input_order_cannot_affect_selection(self):
        for option in Strategy:
            seen = []
            def reveal(key):
                seen.append(key)
                return "yes"
            trace = replay(self.deck, option, reveal, limit=10)
            self.assertEqual(seen, [r["id"] for r in trace])
            self.assertEqual(len(set(seen)), len(self.deck))
            self.assertEqual(len(seen), len(self.deck))
            for n in range(len(trace)):
                known = set(seen[:n])
                masked = replay(dict(reversed(list(self.deck.items()))), option,
                                lambda i: "yes" if i in known else "no", limit=n+1)
                self.assertEqual(masked[:n], trace[:n])
                self.assertEqual(masked[n]["id"], seen[n])
