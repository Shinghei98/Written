"""Fictional game receipts, prior votes and exact gates. No model or database."""
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase

import card_delivery
import card_learning_deck
import swipe_feedback as feedback
import swipe_receipts as receipts
from test_card_learning import collect, event, review
from test_live_card_policy import report
from test_direct_pooling import bound, direct
from test_swipe_feedback import OWNER, IMPORT, REV, database, permission, response


class GameDelivery(TestCase):
    def setUp(self):
        data = report("Cloud Bay", "Day Hill", "Leaf Town", "Wind Band")
        for e in data["evidence"]:
            e.update(source="steam", action="Game in library")
        data["evidence"][0].update(action="Play time", context="Cloud Bay totals 80 hours")
        data["evidence"][3].update(source="photos", action="Saved", context="Wind Band concert poster")
        raw = receipts._json(bound(data, direct("game","Cloud Bay",1,"diagnostic","targeted"),
            direct("game","Day Hill",2,"targeted","targeted"), direct("game","Leaf Town",3),
            direct("group","Wind Band",4))).encode()
        self.digest = receipts.sha256(raw).hexdigest()
        self.permission = permission()
        self.permission["inputs"][REV]["sources"].append("steam")
        with TemporaryDirectory() as cache:
            cards, _ = card_delivery.sealed(raw, self.digest, cache, lambda: None, (), owner=OWNER)
        self.cards = {c["question"]: c for c in cards}
        self.documented = self.cards["Have you ever played Cloud Bay?"]
        self.known = self.cards["Do you like Cloud Bay?"]
        self.play = self.cards["Have you ever played Day Hill?"]
        self.like = self.cards["Do you like Day Hill?"]
        self.other = self.cards["Have you ever played Leaf Town?"]

    def bind(self, c):
        return receipts.bind(c, OWNER, IMPORT, REV, self.digest)

    def test_historical_policy_and_negative_gates_cannot_be_republished(self):
        for older in (True, False):
            card = deepcopy(self.play)
            if older:
                card["_trace"]["ontology"]["selection_version"] = "written-cards-4"
                if "ontology_trace" in card:
                    card["ontology_trace"]["selection_version"] = "written-cards-4"
            else:
                card["_trace"]["skip_if_yes"] = [self.other["id"]]
            with self.assertRaises(ValueError):
                card_delivery.validate([card])

    def test_same_game_has_two_propositions_and_only_one_preference_vote(self):
        known, played, liked = map(self.bind, [self.known, self.play, self.like])
        self.assertEqual(known["requires_yes"], self.documented["id"])
        self.assertEqual(liked["requires_yes"], played["id"])
        self.assertNotEqual(played["id"], liked["id"])
        self.assertNotEqual(played["concept_key"], liked["concept_key"])
        self.assertNotEqual(played["provenance"]["ontology"]["proposition"],
                            liked["provenance"]["ontology"]["proposition"])
        self.assertEqual(set(receipts.sq.delivery(liked)), {"id", "question"})
        history = [response(played), response(liked, "yes", day=2),
                   response(liked, "no", day=3, edited=True), response(known, "neutral")]
        labels, _ = feedback.collect(database(history), {"p": self.permission}, "development")
        self.assertEqual(len(labels), 3)
        self.assertEqual({x["card"]["family"] for x in labels}, {"game"})
        targets = {x["card"]["id"]: feedback.learning.target(x, "interest") for x in labels}
        self.assertEqual(targets, {played["id"]: None, liked["id"]: 0, known["id"]: None})

    def test_v1_play_vote_still_matches_play_and_never_retires_taste(self):
        legacy = deepcopy(self.play)
        legacy["_trace"]["selection"] = legacy["_trace"]["policy"]["policy_version"] = "written-card-policy-v1"
        prior, liked = self.bind(legacy), self.bind(self.like)
        self.assertEqual(prior["concept_key"], self.bind(self.play)["concept_key"])
        history = [response(prior), response(liked, "no", day=2)]
        labels, _ = feedback.collect(database(history), {"p": self.permission}, "development")
        self.assertCountEqual([(v["card"]["evidence"], feedback.learning.target(v, "interest"))
                               for v in labels], [(prior["provenance"]["receipt"], None),
                                                  (liked["provenance"]["receipt"], 0)])

    def test_standalone_artist_retains_type_and_rejects_old_genre_gate(self):
        artist = self.cards["Do you like Wind Band?"]
        wire = self.bind(artist)
        self.assertEqual(wire["artist_type"], "group")
        self.assertFalse({"requires_yes", "requires_any_yes"} & wire.keys())
        gated = deepcopy(artist)
        gated["_trace"]["policy"]["requires_yes"] = gated["requires_yes"] = self.play["id"]
        with self.assertRaises(ValueError):
            card_delivery.validate([self.play, gated])
        invalid = deepcopy(artist)
        invalid["_trace"]["policy"].pop("artist_type")
        with self.assertRaises(ValueError):
            card_delivery.validate([invalid])

    def test_changed_gate_or_intent_fails_before_publication_and_on_receipt_read(self):
        for changes in (dict(requires_yes=self.other["id"]), dict(requires_yes=self.known["id"]),
                        dict(requires_any_yes=[self.play["id"]]), dict(category="topic"),
                        dict(policy_version="written-card-policy-v1"), {}):
            altered = deepcopy(self.like)
            rule = altered["_trace"]["policy"]
            if changes:
                rule.update(changes)
            else:
                rule.pop("requires_yes")
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    card_delivery.validate([self.play, self.other, self.documented, self.known, altered])
                with self.assertRaises(ValueError):
                    self.bind(altered)
        detached = deepcopy(self.like)
        detached["_trace"]["policy"].pop("requires_yes")
        detached.pop("requires_yes")
        detached["_trace"]["ontology"]["decision"] = "ready"
        with self.assertRaises(ValueError):
            card_delivery.validate([self.play, detached])
        mixed = deepcopy(self.like)
        mixed["_trace"]["intent"] = "game_experience"
        with self.assertRaises(ValueError):
            self.bind(mixed)

    def test_offline_deck_keeps_prerequisite_private_and_rechecks_edits(self):
        def project(*questions):
            claims = {c["claim_ids"][0]: dict(id=c["claim_ids"][0], category="game", ids=c["evidence_ids"])
                      for c in questions}
            deck = dict(questions=questions, claims=list(claims.values()))
            return card_learning_deck.project(deck, [], "synthetic", "fixture")["cards"]

        cards = project(self.play, self.like, self.documented, self.known)
        self.assertNotIn("Day Hill", str(cards))
        run = review("one", *cards)
        for answer in ("no", "neutral"):
            self.assertEqual(len(collect([run], [event(run, answer), event(run, "yes", 1, day=2)])), 1)
        votes = [event(run, "yes"), event(run, "no", 1, day=2)]
        self.assertEqual(len(collect([run], votes)), 2)
        self.assertEqual(len(collect([run], votes + [event(run, "no", day=3, origin="edit")])), 1)
        with self.assertRaises(ValueError):
            project(self.play, self.other, dict(self.like, requires_yes=self.other["id"]))
