"""Synthetic evidence only. No readers, services or saved participant profiles."""

from datetime import date
import unittest

from written_ontology.v1 import Packet, Proposition, Store, extraction, links, scoring


def obs(i, event="outing", *, action="Watched", source="video", when="2030-04"):
    return dict(id=i, owner="one", synthetic=True, event=event, date=when,
                action=action, source=source, context="Example " + str(i))


class GraphScore(unittest.TestCase):
    at = date(2030, 5, 1)

    def setUp(self):
        self.store = self.enterContext(Store(synthetic=True))
        for k in ("leaf", "left", "right", "root", "other"):
            self.store.register(k, "concept", k, seed=True)

    def add(self, term, *rows, relationship="interest", action="", status="unknown",
            qualifier="", **kwargs):
        packet = Packet("one", "offline", rows, allowed_sources={r["source"] for r in rows},
                        synthetic=True)
        return self.store.record(packet, Proposition(term, relationship, action, status, qualifier),
                                 [r["id"] for r in rows], reason="Example only", **kwargs)

    def link(self, a, b, relation="is_a_type_of", **kwargs):
        with self.store.db:
            links.link(self.store.db, a, relation, b, verified=True, **kwargs)

    def scores(self, **kwargs):
        ranked = scoring.rank(self.store, "one", as_of=self.at, **kwargs)
        return {row["claim"]["term"]: row for row in ranked}

    def test_diamond_and_repeated_ids_count_one_choice_no_siblings(self):
        for a, b in [("leaf", "left"), ("leaf", "right"), ("left", "root"),
                     ("right", "root"), ("other", "root")]:
            self.link(a, b)
        self.add("leaf", obs("a"))
        one = self.scores()
        self.assertEqual(one.keys(), {"leaf", "left", "right", "root"})
        self.assertEqual(self.scores(graph=False).keys(), {"leaf"})
        self.assertEqual(len(one["root"]["contributions"]), 1)
        self.assertEqual(len(one["root"]["contributions"][0]["path"]), 2)
        self.assertLess(one["root"]["support"], one["left"]["support"])
        self.assertIsNone(one["root"]["receipt"])
        self.add("leaf", obs("a"), obs("b"), obs("c", source="photos", action="Screenshot"))
        self.add("left", obs("a"))
        many = self.scores()
        self.assertEqual(one["leaf"]["support"], many["leaf"]["support"])
        self.assertEqual(many["root"]["episodes"], 1)
        self.assertEqual(many["root"]["sources"], {"video": ["a", "b"], "photos": ["c"]})
        self.assertEqual(len(self.store.review("one")), 2)

    def test_independent_corroboration_beats_volume_and_unknowns(self):
        self.add("leaf", obs("a"))
        self.add("root", obs("a"), obs("b", "second"))
        self.add("other", *(obs(str(i), str(i)) for i in range(100)))
        self.add("left", obs("c", "first"), obs("d", "second", source="library"))
        self.add("right", *(obs(f"u{i}", None) for i in range(40)))
        rows = self.scores()
        self.assertEqual(rows["leaf"]["support"], rows["right"]["support"])
        self.assertEqual(rows["right"]["episodes"], 0)
        self.assertLess(rows["leaf"]["support"], rows["root"]["support"])
        self.assertLess(rows["root"]["support"], rows["other"]["support"])
        self.assertLess(rows["other"]["support"], rows["left"]["support"])

    def test_provisional_and_sparse_interests_retained(self):
        self.store.register("new", "concept", "A novel subject")
        self.link("new", "left")
        self.add("new", obs("a"), dimensions={"specificity": "high", "commitment": "high"})
        self.add("other", obs("a"), dimensions={"specificity": "low", "rival": "high"})
        rows = self.scores()
        self.assertNotIn("left", rows)
        self.assertGreater(rows["new"]["support"], rows["other"]["support"])
        self.assertEqual(rows["new"]["confidence"], "tentative")
        self.assertFalse(self.store.term("new")["shared"])

    def test_pending_from_stage_two_with_missing_tags_never_loses_evidence(self):
        rows = [obs("a"), obs("b", "independent")]
        packet = Packet("one", "offline", rows, allowed_sources={"video"}, synthetic=True)
        claims = {k: dict(label="A new topic", kind="interest", confidence="tentative",
                          ids=[k], reason="A single lead") for k in ("a", "b")}
        tags = [dict(id=1, term="Unseen", type="concept", domain="", parent="root",
                     relationship="interest", action="", basis="reported")]
        panel = extraction.panel(rows, claims, claims, {k: dict(target=k) for k in claims},
                                 tags, model=packet.model)
        results = scoring.preview(self.store, packet, panel, as_of=self.at)
        self.assertEqual(results.keys(), claims.keys())
        self.assertEqual(results["a"]["resolution"], "novel")
        self.assertEqual(results["b"]["resolution"], "missing")
        self.assertEqual(results["a"]["support"], results["b"]["support"])
        self.assertGreater(results["a"]["support"], 0)
        self.assertEqual(results["a"]["contributions"][0]["basis"], "inferred")
        self.assertEqual(self.scores(), {})

    def test_qualifiers_experiences_and_past_interests_do_not_propagate(self):
        for k in ("a", "b", "parent"):
            self.store.register(k, "activity", k)
        self.link("a", "parent")
        self.link("b", "parent")
        self.add("a", obs("a", when="1998-02"), relationship="experience", action="tried")
        self.add("b", obs("b"), relationship="experience", action="tried")
        self.add("a", obs("x"), status="former")
        self.add("b", obs("y"), qualifier="specific-role")
        rows = scoring.rank(self.store, "one", as_of=self.at)
        self.assertEqual(len(rows), 4)
        self.assertNotIn("parent", {r["claim"]["term"] for r in rows})
        self.assertEqual(len({r["support"] for r in rows
                              if r["claim"]["relationship"] == "experience"}), 1)

    def test_rejection_hiding_and_visibility_of_indirect_contributions(self):
        self.link("leaf", "left")
        self.link("left", "root")
        self.add("leaf", obs("a"))
        middle = self.add("left", obs("b", "two"))
        top = self.add("root", obs("c", "three"))
        self.assertEqual(self.scores(freeze=True)["root"]["episodes"], 3)
        self.store.respond("one", top, "true", event_id="1")
        self.store.respond("one", middle, "hide", event_id="2")
        self.assertNotIn("left", self.scores())
        self.assertEqual(self.scores()["root"]["episodes"], 1)
        self.assertFalse(scoring.fit(self.store, {"one": ()}).adjustments)
        self.store.respond("one", middle, "restore", event_id="3")
        self.assertTrue(scoring.fit(self.store, {"one": ()}).adjustments)
        self.store.respond("one", middle, "false", event_id="4")
        self.assertEqual(self.scores()["root"]["episodes"], 1)
        self.assertEqual(self.scores()["left"]["support"], 0)

    def test_credit_only_corroborates_and_direction_is_independent(self):
        self.store.register("book", "work", "Book")
        self.store.register("artist", "person", "Artist")
        self.link("book", "artist", "credited_to", role="designer")
        self.add("book", obs("a"))
        self.assertEqual(self.scores().keys(), {"book"})
        receipt = self.add("artist", obs("b", "new", source="library"))
        self.assertEqual(self.scores(graph=False)["artist"]["episodes"], 1)
        scores = self.scores(freeze=True)
        self.assertEqual(scores["artist"]["episodes"], 2)
        self.store.respond("one", receipt, "true", event_id="answer")
        weights = scoring.fit(self.store, {"one": ()})
        self.assertIn("relation:forward:credited_to:designer", weights.adjustments)
        self.assertNotIn("relation:inverse:credited_to:designer", weights.adjustments)
        with self.store.db:
            links.revoke(self.store.db, "book", "credited_to", "artist", role="designer")
        self.assertEqual(self.scores()["artist"]["episodes"], 1)
        self.assertEqual(scoring.prediction(self.store, "one", receipt)["episodes"], 2)
        self.assertIsNone(scoring.prediction(self.store, "another", receipt))
        self.assertEqual(scoring.fit(self.store, {"one": ()}).version, weights.version)

    def test_facts_need_verification_and_context(self):
        self.store.register("p", "person", "Artist")
        self.store.register("g", "group", "Group")
        with self.store.db:
            links.link(self.store.db, "p", "is_a_member_of", "g")
        receipt = self.add("p", obs("a"))
        self.add("g", obs("b", "later"))
        self.assertEqual(self.scores()["g"]["episodes"], 1)
        self.link("p", "g", "is_a_member_of", context="season two")
        self.assertEqual(self.scores()["g"]["episodes"], 1)
        key = links.neighbors(self.store.db, "p")[0]["weight_key"]
        self.assertEqual(self.scores(contexts={receipt: [key]})["g"]["episodes"], 2)

    def test_character_only_corroborates_an_independent_work_proposal(self):
        self.store.register("c", "character", "Fictional character")
        self.store.register("w", "work", "Work")
        self.link("c", "w", "appears_in")
        self.add("c", obs("a"), confidence="supported", readings={"a":"diagnostic"})
        self.assertNotIn("w", self.scores())
        self.assertEqual([(r["claim"]["term"], r["ask"]) for r in self.store.review("one")],
                         [("c", False)])
        receipt = self.add("w", obs("b", "other", action="Searched"))
        work = self.scores()["w"]
        self.assertEqual(work["receipt"], receipt)
        self.assertEqual(work["episodes"], 2)
        self.assertIsNone(work["answer"])
        self.assertEqual(work["diagnosticity"]["outcome"], "ask")

    def test_versions_grants_and_frozen_predictions(self):
        receipt = self.add("leaf", obs("a"), basis="reported", favorite=True)
        self.assertEqual(self.scores(freeze=True)["leaf"]["importance"], 100)
        self.scores(freeze=True)
        with self.assertRaises(ValueError):
            self.scores(weights=scoring.Weights(False))
        with self.assertRaises(ValueError):
            scoring.rank(self.store, "one", as_of=date(2031, 1, 1), freeze=True)
        self.store.respond("one", receipt, "false", event_id="no")
        self.assertEqual(self.scores()["leaf"]["importance"], 0)
        self.assertFalse(scoring.rank(self.store, "another", as_of=self.at))

    def test_experience_feedback_cannot_train_preference(self):
        self.store.register("print", "activity", "Printmaking")
        tried = self.add("print", obs("a"), relationship="experience", action="tried")
        liked = self.add("print", obs("a"))
        def support(**kwargs):
            rows = scoring.rank(self.store, "one", as_of=self.at, **kwargs)
            return next(r["support"] for r in rows if r["receipt"] == liked)
        baseline = support(freeze=True)
        self.store.respond("one", tried, "true", event_id="tried")
        weights = scoring.fit(self.store, {"one": ()})
        self.assertTrue(weights.adjustments)
        self.assertEqual(support(weights=weights), baseline)

    def test_recent_interest_and_family_aliases(self):
        self.add("left", obs("old", when="2004-06"))
        self.add("right", obs("recent"))
        self.add("root", obs("a", source="apple_calendar"), obs("b", "later", source="google_calendar"))
        self.add("other", obs("x", source="calendar"), obs("y", "later", source="calendar"))
        rows = self.scores()
        self.assertGreater(rows["right"]["support"], rows["left"]["support"])
        self.assertGreater(rows["left"]["support"], 0)
        self.assertEqual(rows["root"]["support"], rows["other"]["support"])
