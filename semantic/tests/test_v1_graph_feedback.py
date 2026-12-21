"""Invented records only, including the test of real-store grant handling."""

from datetime import date
import unittest

from written_ontology.v1 import scoring, links, Store, Packet, Proposition


class GraphFeedback(unittest.TestCase):
    at = date(2026, 5, 1)
    parent = Proposition("earth", "interest")
    child = Proposition("rocks", "interest")

    def store(self, synthetic=True):
        store = self.enterContext(Store(synthetic=synthetic))
        store.register("earth", "concept", "Earth science", seed=True)
        store.register("rocks", "concept", "Geology", seed=True)
        with store.db:
            links.link(store.db, "rocks", "is_a_type_of", "earth", verified=True)
        return store

    def add(self, store, owner, claim, token):
        row = dict(id=token, owner=owner, synthetic=store.synthetic, event=token,
                   source="youtube", action="watched", date="2026-04-03",
                   context="A short lecture on " + store.term(claim.term)["label"])
        packet = Packet(owner, "fixture", [row], allowed_sources={"youtube"},
                        synthetic=store.synthetic)
        receipt = store.record(packet, claim, [token], reason="A possible subject of interest.")
        return receipt, packet.fingerprint

    def test_rebuild_from_current_truth_only(self):
        store = self.store()
        receipt, _ = self.add(store, "A", self.parent, "lecture")
        self.add(store, "B", self.parent, "lecture")
        scoring.rank(store, "A", as_of=self.at, freeze=True)

        def support(weights=None):
            rows = scoring.rank(store, "B", as_of=self.at, weights=weights)
            return next(r["support"] for r in rows if r["key"] == self.parent.key("B"))

        def answer(response, event):
            store.respond("A", receipt, response, event_id=event)
            return scoring.fit(store, {"A": ()})

        baseline = support()
        yes = answer("true", "first")
        self.assertGreater(support(yes), baseline)
        self.assertFalse(answer("hide", "private").adjustments)
        self.assertEqual(answer("restore", "visible").adjustments, yes.adjustments)
        no = answer("false", "correction")
        self.assertNotEqual(yes.version, no.version)
        self.assertLess(support(no), baseline)
        self.assertFalse(answer("withdraw", "undo").adjustments)
        self.assertFalse(answer("neutral", "irrelevant").adjustments)

    def test_unscored_answer_cannot_borrow_another_revisions_prediction(self):
        store = self.store()
        self.add(store, "A", self.parent, "original")
        scoring.rank(store, "A", as_of=self.at, freeze=True)
        newer, _ = self.add(store, "A", self.parent, "replacement")
        scoring.rank(store, "A", as_of=self.at)
        store.respond("A", newer, "true", event_id="vote")
        scoring.rank(store, "A", as_of=self.at, freeze=True)
        self.assertFalse(scoring.fit(store, {"A": ()}).adjustments)

    def test_parent_feedback_requires_every_contributing_packet(self):
        store = self.store(synthetic=False)
        receipt, parent = self.add(store, "A", self.parent, "general")
        _, child = self.add(store, "A", self.child, "specialist")
        both = {parent, child}
        rows = scoring.rank(store, "A", as_of=self.at, eligible_packets=both, freeze=True)
        self.assertIn(receipt, [r["receipt"] for r in rows if r["key"] == self.parent.key("A")])
        store.respond("A", receipt, "true", event_id="parent-only")
        for grants in ({}, {"A": {parent}}, {"A": {child}}, {"B": both}):
            with self.subTest(grants=grants):
                self.assertFalse(scoring.fit(store, grants).adjustments)
        self.assertTrue(scoring.fit(store, {"A": both}).adjustments)
