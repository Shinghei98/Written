"""A parent answer can contextualize a detail without verifying it."""

from datetime import date
import unittest

from written_ontology.v1 import cards, Packet, Proposition, Store


class CardDetailsTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(Store(synthetic=True))
        for term, kind, subtype in (
            ("City", "place", "City"), ("Museum", "place", "Attraction"),
            ("Cuisine", "concept", "Cuisine"), ("Dish", "object", "Food"),
            ("Band", "group", "Musical group"), ("Member", "person", None),
            ("Field", "concept", "Discipline"), ("Topic", "concept", None),
        ):
            self.store.register(term, kind, term, subtypes=[subtype] if subtype else [], seed=True)

    def record(self, term, *, owner="owner", event="trip", parent=None):
        claim = (Proposition(term, "experience", "visited") if term in ("City", "Museum")
                 else Proposition(term, "interest"))
        eid = f"{term}-{event}"
        packet = Packet(owner, "fixture", [
            dict(id=eid, source="photos", action="Camera capture", context=term,
                 event=event, owner=owner, synthetic=True)
        ], allowed_sources={"photos"}, synthetic=True)
        extra = {} if parent is None else {"detail_of": parent}
        return self.store.record(packet, claim, [eid], reason="A synthetic observation.", **extra)

    def detail(self, receipt):
        rows = cards.Deck(self.store, "owner", as_of=date(2030, 4, 1)).review()
        return next(row for row in rows if row["receipt"] == receipt)

    def test_only_the_parent_gets_a_vote(self):
        for parent, child in (("City", "Museum"), ("Cuisine", "Dish"),
                              ("Band", "Member"), ("Field", "Topic")):
            with self.subTest(parent=parent):
                first = self.record(parent)
                detail = self.record(child, parent=first)
                self.assertEqual(self.detail(detail)["decision"], "detail")
                self.store.respond("owner", first, "true", event_id=parent)
                row = self.detail(detail)
                self.assertEqual(row["detail_of"], first)
                self.assertEqual(row["decision"], "linked_tentative")
                self.assertIsNone(row["answer"])
        self.assertCountEqual([e["term"] for e in self.store.examples("owner")],
                              ["City", "Cuisine", "Band", "Field"])

    def test_recompute_on_correction_hiding_and_revised_receipt(self):
        first = self.record("City")
        detail = self.record("Museum", parent=first)
        changes = [("true", "linked_tentative"), ("hide", "detail"), ("restore", "linked_tentative"),
                   ("false", "detail"), ("true", "linked_tentative")]
        for i, (response, expected) in enumerate(changes):
            self.store.respond("owner", first, response, event_id=f"tap-{i}")
            self.assertEqual(self.detail(detail)["decision"], expected)
        self.record("City", event="later")
        self.assertEqual(self.detail(detail)["decision"], "detail")

    def test_explicit_child_correction_wins(self):
        first = self.record("Band")
        detail = self.record("Member", parent=first)
        self.store.respond("owner", first, "true", event_id="yes")
        self.store.respond("owner", detail, "false", event_id="correction")
        row = self.detail(detail)
        self.assertEqual(row["answer"], "false")
        self.assertEqual(row["decision"], "answered")

    def test_bad_parent_bindings_are_rejected(self):
        city = self.record("City")
        field = self.record("Field")
        for child, parent, options in (
            ("Member", city, {}), ("Topic", field, {"owner": "other"}),
            ("Field", field, {}), ("Museum", city, {"event": "different-trip"}),
            ("Museum", city, {"event": None}),
        ):
            with self.subTest(child=child), self.assertRaises(ValueError):
                self.record(child, parent=parent, **options)
