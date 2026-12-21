"""Synthetic v1.1 examples. No snapshots, profiles, credentials or remote services."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from written_ontology.v1 import Packet, Proposition, Store, links
from written_ontology.v1.__main__ import demo


def observation(eid, *, owner="A", **fields):
    return dict(dict(id=eid, owner=owner, source="fixture", action="saved",
                     context="A local short course", synthetic=True), **fields)


def packet(*rows, owner="A", model="reader-1"):
    return Packet(owner, model, rows or [observation("1", owner=owner)],
                  allowed_sources={"fixture", "camera"}, synthetic=True)


class Tests(unittest.TestCase):
    def setUp(self):
        self.s = Store(synthetic=True)
        self.addCleanup(self.s.db.close)
        self.s.register("a", "activity", "Letterpress", aliases=["活版印刷"])
        self.interest = Proposition("a", "interest")
        self.tried = Proposition("a", "experience", "tried")

    def record(self, prop=None, *, owner="A", **kw):
        return self.s.record(packet(owner=owner), prop or self.interest, ["1"],
                             reason="A course was deliberately saved.", **kw)

    def test_one_experience_is_a_story_without_assuming_shared_taste(self):
        scenario = demo()
        self.assertEqual(scenario["first"], ["Have you ever tried bookbinding?"])
        self.assertEqual(scenario["after_yes"], ["Do you enjoy bookbinding?"])
        self.assertEqual([(c["episodes"], c["answer"]) for c in scenario["claims"]],
                         [(1, "true"), (2, "false")])
        self.assertEqual(len(scenario["claims"][0]["evidence_ids"]), 3)

    def test_exact_alias_reuse_without_punctuation_or_homonym_collapse(self):
        self.assertEqual(self.s.candidates("活版印刷"), ["a"])
        self.assertEqual(self.s.candidates("LETTERPRESS"), ["a"])
        self.s.register("w", "work", "Letterpress")
        self.assertEqual(self.s.candidates("Letterpress"), ["a", "w"])
        self.s.register("lang", "concept", "C++", seed=True)
        self.assertEqual(self.s.candidates("C"), [])
        self.assertEqual(self.s.candidates("new discovery"), [])
        with self.assertRaises(ValueError):
            self.s.register("a", "activity", "Studio tour")
        with self.assertRaises(ValueError):
            self.s.register("bad", "work", "Rollback", aliases=["Good", " "])
        self.assertEqual(self.s.candidates("Rollback"), [])

    def test_propositions_keep_actions_time_and_owner_distinct(self):
        self.s.register("work", "work", "A fictional title")
        read = Proposition("work", "experience", "read")
        watch = replace(read, action="watched")
        a, b = self.record(read), self.record(watch)
        self.s.respond("A", a, "true", event_id="t1")
        self.assertNotEqual(a, b)
        self.assertNotEqual(read.key("A"), read.key("B"))
        self.assertNotEqual(read.key("A"), watch.key("A"))
        self.assertNotEqual(read.key("A"), replace(read, status="former").key("A"))
        self.assertNotEqual(read.key("A"), replace(read, qualifier="edition-1").key("A"))
        self.assertEqual([x["answer"] for x in self.s.review("A")], ["true", None])

    def test_answers_survive_rewording_and_new_model_with_original_receipt(self):
        first = self.record(question="Do you like letterpress?", value="A possible creative pursuit.")
        self.s.respond("A", first, "false", event_id="t1")
        later = self.s.record(packet(observation("2"), model="reader-2"), self.interest, ["2"],
                              question="Do you enjoy letterpress?", value="A possible creative pursuit.",
                              reason="A second choice.", policy="changed")
        self.assertNotEqual(later, first)
        only, = self.s.review("A")
        self.assertFalse(only["ask"])
        self.assertEqual(only["answer"], "false")
        self.assertEqual(only["ids"], ["2"])
        self.assertEqual(only["history_ids"], ["1", "2"])
        self.assertEqual(self.s.inspect("A", first)["question"], "Do you like letterpress?")
        label, = self.s.examples("A")
        self.assertEqual(label["evidence"], ["1"])
        self.assertEqual(label["model"], "reader-1")
        self.assertEqual(label["relationship"], "interest")
        self.assertIs(label["truth"], False)
        self.assertTrue(label["relevant"])

    def test_invalid_packets_and_scope(self):
        valid = observation("1")
        for bad in [dict(owner="B"), dict(source="other"), dict(synthetic=False),
                    dict(excluded=True), dict(revoked=True), dict(hidden=True),
                    dict(extra="raw data"), dict(action="")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                packet(dict(valid, **bad))
        with self.assertRaises(TypeError):
            replace(packet(), owner="other")
        self.assertEqual(len(packet(valid, valid).records), 1)
        with self.assertRaises(ValueError):
            packet(valid, dict(valid, context="A different choice"))
        with Store(synthetic=False) as other, self.assertRaises(ValueError):
            other.record(packet(), self.interest, ["1"], reason="Wrong store")

    def test_packet_specific_citations_and_atomic_failure(self):
        self.record()
        for ids in (["1"], [], ["2", "2"]):
            with self.assertRaises(ValueError):
                self.s.record(packet(observation("2")), self.interest, ids, reason="Bad citation")
        with self.assertRaises(ValueError):
            self.s.record(packet(observation("2"), observation("1", context="Changed")),
                          self.interest, ["2", "1"], reason="Same ID changed")
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM evidence").fetchone()[0], 1)
        self.assertEqual(self.s.review("A")[0]["unknown_episodes"], 1)

    def test_owner_isolation_on_shared_terms_and_evidence_ids(self):
        receipt = self.record()
        with self.assertRaises(ValueError):
            self.s.inspect("B", receipt)
        with self.assertRaises(ValueError):
            self.s.respond("B", receipt, "true", event_id="attack")
        b = self.s.record(packet(observation("1", owner="B", context="Something else"), owner="B"),
                          self.interest, ["1"], reason="A different action")
        self.s.respond("B", b, "true", event_id="b1")
        self.assertEqual(self.s.inspect("A", receipt)["evidence"][0]["context"], "A local short course")
        self.assertEqual(list(self.s.examples("A")), [])

    def test_correction_and_retries_do_not_multiply_votes(self):
        receipt = self.record()
        self.s.respond("A", receipt, "true", event_id="t1")
        self.s.respond("A", receipt, "false", event_id="t2")
        self.s.respond("A", receipt, "true", event_id="t1")
        with self.assertRaises(ValueError):
            self.s.respond("A", receipt, "true", event_id="t2")
        label, = self.s.examples("A")
        self.assertIs(label["truth"], False)
        self.s.respond("A", receipt, "withdraw", event_id="t3")
        self.assertEqual(list(self.s.examples("A")), [])
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM feedback").fetchone()[0], 3)

    def test_neutral_is_only_a_relevance_label(self):
        r = self.record(question="Do you enjoy letterpress?", value="A possible hobby.")
        self.s.respond("A", r, "neutral", event_id="t1")
        self.assertFalse(self.s.review("A")[0]["ask"])
        label, = self.s.examples("A")
        self.assertIsNone(label["truth"])
        self.assertFalse(label["relevant"])

    def test_prerequisite_is_rechecked_after_correction(self):
        a = self.record(self.tried)
        b = self.record(question="Do you enjoy letterpress?", value="Separate enjoyment from trying.",
                        requires=[self.tried.key("A")])
        self.assertFalse(self.s.review("A")[1]["ask"])
        self.s.respond("A", a, "true", event_id="t1")
        self.assertTrue(self.s.review("A")[1]["ask"])
        self.s.respond("A", a, "false", event_id="t2")
        self.assertFalse(self.s.review("A")[1]["ask"])
        with self.assertRaises(ValueError):
            self.s.respond("A", b, "true", event_id="stale")
        self.assertEqual(len(list(self.s.examples("A"))), 1)

    def test_question_needs_distinct_purpose_and_eligible_subject(self):
        self.s.register("z", "character", "Storybook protagonist")
        self.assertFalse(self.s.review("A"))
        with self.assertRaises(ValueError):
            self.record(question="Did you encounter this?")
        internal = Proposition("a", "familiarity")
        self.record(internal)
        self.record(Proposition("a", "intention"))
        self.assertFalse(self.s.review("A"))
        for prop in (internal, Proposition("z", "interest")):
            with self.assertRaises(ValueError):
                self.record(prop, question="Do you like this?", value="An invalid card.")
        self.record(Proposition("z", "interest"))
        self.assertFalse(self.s.review("A")[0]["ask"])

    def test_ownership_scope_and_residence(self):
        self.s.register("o", "object", "Camera", subtypes=["Electronic device"])
        self.s.register("p", "object", "Dog", subtypes=["Animal"])
        self.s.register("x", "place", "Example City", subtypes=["City"])
        for prop in (Proposition("o", "pet_ownership"), Proposition("o", "experience", "tried"),
                     Proposition("x", "experience", "lived_in"), Proposition("a", "experience", "read")):
            with self.assertRaises(ValueError):
                self.record(prop)
        self.record(Proposition("p", "pet_ownership"))
        self.record(Proposition("x", "experience", "lived_in"), basis="reported")
        with self.assertRaises(ValueError):
            Proposition("a", "interest", "tried")

    def test_evidence_quality_and_favorite_are_explicit(self):
        with self.assertRaises(ValueError):
            self.record(favorite=True)
        with self.assertRaises(ValueError):
            self.record(self.tried, favorite=True, basis="reported")
        with self.assertRaises(ValueError):
            self.record(dimensions={"specificity": 0.9})
        r = self.record(basis="reported", favorite=True, dimensions={"specificity": "high"})
        self.assertTrue(self.s.inspect("A", r)["favorite"])
        self.s.respond("A", r, "true", event_id="vote")
        label, = self.s.examples("A")
        self.assertEqual(label["dimensions"]["specificity"], "high")
        self.assertEqual(label["dimensions"]["persistence"], "unknown")
        self.assertTrue(label["synthetic"])

    def test_graph_support_keeps_original_choices_and_direct_answers(self):
        for key in ("c1", "c2", "parent"):
            self.s.register(key, "concept", key, seed=True)
        with self.s.db:
            for child in ("c1", "c2"):
                links.link(self.s.db, child, "is_a_type_of", "parent", verified=True)
        evidence = packet(observation("1", event="trip"), observation("2", source="camera", event="trip"))
        first = self.s.record(evidence, Proposition("c1", "interest"), ["1"], reason="One choice.")
        second = self.s.record(evidence, Proposition("c2", "interest"), ["1", "2"], reason="Same choice.")
        result = self.s.interest_support("A", "parent")
        self.assertEqual(len(result["evidence"]), 2)
        self.assertEqual(result["episodes"], ["trip"])
        self.assertEqual(result["receipts"]["1"], [first, second])
        self.assertEqual(len(self.s.review("A")), 2)
        self.assertEqual(list(self.s.examples("A")), [])
        self.s.respond("A", second, "false", event_id="reject")
        self.assertEqual(self.s.interest_support("A", "parent")["receipts"], {"1": [first]})
        self.s.respond("A", first, "hide", event_id="hide")
        self.assertEqual(self.s.interest_support("A", "parent")["evidence"], [])
        self.s.respond("A", first, "restore", event_id="restore")
        parent = self.s.record(evidence, Proposition("parent", "interest"), ["1"], reason="Broader choice.")
        self.s.respond("A", parent, "false", event_id="no")
        self.assertEqual(self.s.interest_support("A", "parent")["evidence"], [])
        self.assertEqual(self.s.interest_support("A", "c1")["receipts"], {"1": [first]})

    def test_growth_requires_distinct_users_and_reverses(self):
        self.s.register("c", "concept", "Printmaking", subtypes=["Discipline"])
        self.s.register("arts", "concept", "Arts", seed=True)
        links.link(self.s.db, "c", "is_a_type_of", "arts", verified=True)
        subject = Proposition("c", "interest")
        a = self.record(subject)
        self.assertEqual(self.s.candidates("Printmaking"), [])
        self.assertEqual(self.s.candidates("Printmaking", owner="A"), ["c"])
        self.assertEqual(self.s.candidates("Printmaking", owner="B"), [])
        self.s.respond("A", a, "true", event_id="a1")
        a2 = self.record(replace(subject, status="current"))
        self.s.respond("A", a2, "true", event_id="a2")
        self.assertEqual(links.ancestors(self.s.db, "c"), [])
        rejected = self.record(subject, owner="C")
        self.s.respond("C", rejected, "false", event_id="c1")
        b = self.record(subject, owner="B", discovery="assisted")
        self.s.respond("B", b, "true", event_id="b1")
        self.assertEqual(links.ancestors(self.s.db, "c"), ["arts"])
        self.assertEqual(self.s.candidates("Printmaking"), ["c"])
        self.s.respond("B", b, "withdraw", event_id="b2")
        self.assertEqual(self.s.candidates("Printmaking"), [])
        self.assertEqual(links.ancestors(self.s.db, "c"), [])
        self.assertEqual(len(self.s.review("B")), 1)

    def test_persistent_history_and_visibility_are_separate_from_admission(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.db"
            with Store(path, synthetic=True) as s:
                s.register("c", "concept", "Ceramics")
                for owner in ("A", "B", "C"):
                    receipt = s.record(packet(owner=owner), Proposition("c", "interest"), ["1"],
                                       reason="An independent choice.")
                    s.respond(owner, receipt, "true", event_id="t1")
            with self.assertRaises(ValueError):
                Store(path, synthetic=False)
            with Store(path, synthetic=True, threshold=5) as s:
                s.respond("C", receipt, "withdraw", event_id="t2")
                self.assertEqual(s.term("c")["admitted_at_threshold"], 2)
                s.respond("C", receipt, "hide", event_id="t3")
                self.assertEqual(list(s.examples("C")), [])
                s.respond("C", receipt, "restore", event_id="t4")
                self.assertEqual(s.review("C")[0]["answer"], None)
                b = s.review("B")[0]["receipt"]
                s.respond("B", b, "hide", event_id="t2")
                self.assertEqual(s.review("B"), [])
                self.assertEqual(list(s.examples("B")), [])
                self.assertTrue(s.term("c")["shared"])
                s.respond("B", b, "restore", event_id="t3")
                self.assertEqual(s.review("B")[0]["answer"], "true")
                self.assertTrue(s.term("c")["shared"])
                s.respond("B", b, "false", event_id="t4")
                self.assertFalse(s.term("c")["shared"])
