"""One owner-scoped inventory per plan. All observations here are invented."""

from datetime import date
import unittest

from written_ontology.v1 import Packet, Proposition, Store, cards, scoring


class InventoryTests(unittest.TestCase):
    day = date(2030, 5, 4)

    def setUp(self):
        self.store = self.enterContext(Store(synthetic=True))

    def test_reverse_order_chain_and_cycles_are_bounded(self):
        size = 2000
        gates = {k: [(k-1,)] if k else [] for k in reversed(range(size))}
        gates.update(loop=[("loop",)], absent=[("missing",)], blocked=[("absent",)])
        self.assertEqual(cards._unlock(gates), list(range(size)))
        answers = {k: dict(answer="true") for k in gates}
        answers[12]["answer"] = "false"
        self.assertEqual(cards._unlock(gates, answers=answers), set(range(13)))

    def test_independent_prerequisites_keep_rank_and_only_unlock_once(self):
        gates = {"child": [("last",)], "first": [], "last": [], "other": [("first",)]}
        self.assertEqual(cards._unlock(gates), ["first", "last", "other", "child"])
        gates["child"] = [("first", "last"), ("other",)]
        answers = {k: dict(answer="true") for k in gates}
        answers["other"]["answer"] = "neutral"
        self.assertNotIn("child", cards._unlock(gates, answers=answers))
        answers["other"]["answer"] = "true"
        answers["last"]["answer"] = "false"
        self.assertIn("child", cards._unlock(gates, answers=answers))

    def add(self, term, token, *, owner="A", relationship="interest", action="", **kwargs):
        self.store.register(term, "activity", term, seed=True)
        packet = Packet(owner, "fixture", [
            dict(owner=owner, synthetic=self.store.synthetic, id=token, event=owner + token,
                 source="library", action="Saved", context="Private example for " + owner)
        ], allowed_sources={"library"}, synthetic=self.store.synthetic)
        prop = Proposition(term, relationship, action)
        prompt = {} if prop.internal() else dict(question=f"Check {term}?", value="Check a choice.")
        receipt = self.store.record(packet, prop, [token], reason="Example", **prompt, **kwargs)
        return receipt, packet.fingerprint

    def test_one_read_with_shared_citations_history_and_internal_rows(self):
        old, _ = self.add("Printing", "old")
        current, _ = self.add("Printing", "one")
        self.add("Drawing", "one")
        self.add("Drawing", "one", relationship="intention")
        self.add("Printing", "one", owner="B")
        queries = []
        self.store.db.set_trace_callback(queries.append)
        rows, scores, _ = cards.Deck(self.store, "A", as_of=self.day).schedule()
        self.store.db.set_trace_callback(None)
        for table in ("claims", "evidence"):
            queries_for_table = [q for q in queries if f"FROM {table} " in q]
            self.assertEqual(len(queries_for_table), 1, queries_for_table)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(self.store.review("A", include_internal=True)), 3)
        self.assertEqual(scores, {s["key"]: s for s in scoring.rank(self.store, "A", as_of=self.day)})
        for row in rows.values():
            self.assertEqual(row["episodes"], ["Aone"])
            self.assertNotIn("evidence", row)
            self.assertNotIn("diagnosticity", row)
        score = scores[Proposition("Printing", "interest").key("A")]
        self.assertEqual(score["receipt"], current)
        self.assertEqual(score["sources"], {"library": ["one"]})
        self.assertEqual(self.store.inspect("A", old)["ids"], ["old"])

    def test_missing_citation_cannot_borrow_another_owners_record(self):
        for owner in ("A", "B"):
            self.add("Printing", "one", owner=owner)
        self.store.db.execute("DELETE FROM evidence WHERE owner='A'")
        with self.assertRaisesRegex(ValueError, "Incomplete evidence trace"):
            cards.Deck(self.store, "A", as_of=self.day).review()

    def test_revoked_or_hidden_experience_still_blocks_followup(self):
        # Exercise explicit grants using only an in-memory fixture.
        self.store = self.enterContext(Store(synthetic=False))
        tried, proof = self.add("Drawing", "class", relationship="experience", action="tried")
        _, taste = self.add("Drawing", "book", requires=[Proposition("Drawing","experience","tried").key("A")])
        grants = {proof, taste}
        deck = cards.Deck(self.store, "A", as_of=self.day, eligible_packets=grants)
        self.assertIsNotNone(deck.next_card())
        grants.remove(proof)
        self.assertIsNone(deck.next_card())
        grants.add(proof)
        self.store.respond("A", tried, "hide", event_id="hide")
        self.assertEqual([r["decision"] for r in deck.review()], ["waiting"])
