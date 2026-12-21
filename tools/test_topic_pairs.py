"""Synthetic study only. No participant data, network, model or database calls."""
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import card_delivery
import card_learning as learning
import conditional_questions as delivery
from test_direct_pooling import direct, bound
import swipe_feedback as feedback
import swipe_receipts as receipts
import topic_pairs as pairs
from test_card_learning import card, review, event, collect
from test_live_card_policy import report
from test_swipe_feedback import OWNER, IMPORT, REV, response, database, permission


def example():
    root = card("Are you interested in geology?")
    narrower = card("Are you interested in volcanology?", requires_yes=root["id"])
    return [root, narrower]


def answers(run, parent, child):
    values = dict(parent=parent, child=child)
    return [event(run, values[pairs.level(c)], i) for i,c in enumerate(run["deck"]["cards"])]


class Study(TestCase):
    def test_assignment_reproducible_and_only_selected_topic_gate_changes(self):
        root, child = example()
        sibling = card("Are you interested in mineralogy?", requires_yes=root["id"])
        activity = card("Have you ever tried fishing?", "activity","activity","activity_experience")
        enjoyment = card("Do you enjoy fishing?", "activity","activity","activity_preference",
                         requires_yes=activity["id"])
        original = [root, activity, enjoyment, child, sibling]
        before = deepcopy(original)
        orders, chosen = set(), set()
        for i in range(24):
            deck = pairs.arrange(original, str(i))
            self.assertEqual(deck, pairs.arrange(original, str(i)))
            self.assertEqual(deck[2:4], [activity, enjoyment])
            a,b = deck[:2]
            orders.add(pairs.level(a))
            self.assertNotEqual(pairs.level(a),pairs.level(b))
            chosen.add(a["topic_pair"]["child"])
            self.assertEqual(deck[-1]["requires_yes"], root["id"])
            for choice in ("no","neutral"):
                self.assertEqual(len(delivery.visible_questions(deck,{root["id"]:choice})),2)
        self.assertEqual(orders,set(pairs.LEVELS))
        self.assertEqual(chosen,{child["id"],sibling["id"]})
        self.assertEqual(original,before)

    def test_outcomes_edits_and_partial_responses(self):
        run = review("p", *pairs.arrange(example(),"p"))
        for a,b,expected in (("yes","yes","both"),("yes","no","only_parent"),
                             ("no","yes","only_child"),("no","no","neither"),
                             ("neutral","yes","neutral")):
            rows = answers(run,a,b)
            labels = collect([run], rows * 2)
            self.assertEqual(pairs.outcomes(labels),{expected:1})
            self.assertEqual(pairs.outcomes(collect([run], rows[:1])),{"partial":1})
        first = answers(run,"yes","yes")
        update = next(s for s in first if s["question_id"] == example()[0]["id"])
        def corrected(value):
            return collect([run], first + [dict(update, response=value, origin="edit",
                                                 answered_at="2026-02-01T12:00:00Z")])
        self.assertEqual(pairs.outcomes(corrected("no")),{"only_child":1})
        self.assertEqual(pairs.outcomes(corrected("withdraw")),{"partial":1})
        self.assertEqual(learning.train(corrected("neutral"))["topic_levels"]["parent"]["interest"]["labels"],0)

    def test_separate_evidence_weights_and_unseen_people(self):
        runs, rows = [], []
        for i in range(9):
            person = str(i)
            cards = pairs.arrange(example(),person)
            for c in cards:
                c["events"] = 1 if i%2 else 8
            run = review(person, *cards)
            runs.append(run)
            rows.extend(answers(run, "yes", "no" if i%2 else "yes"))
        data = collect(runs[:-1],rows)
        model = learning.train(data)
        heads = model["topic_levels"]
        self.assertEqual(heads["parent"]["interest"]["people"],8)
        self.assertGreater(heads["child"]["interest"]["weights"]["event_scale/3"],0)
        self.assertLess(heads["child"]["interest"]["weights"]["event_scale/0"],0)
        self.assertNotEqual(heads["child"]["interest"],heads["parent"]["interest"])
        held = collect([runs[-1]],rows)
        scores = learning.evaluate(model,held)["topic_levels"]
        self.assertEqual(scores["child"]["separate"]["interest"]["labels"],1)
        self.assertEqual(scores["parent"]["pooled"]["interest"]["people"],1)
        self.assertEqual([q["id"] for q in learning.recommend(runs[-1],data,model)],
                         [q["id"] for q in runs[-1]["deck"]["cards"]])
        self.assertFalse(learning.train(held)["topic_levels"]["child"]["interest"]["weights"])

    def test_sealed_keeps_the_gate_and_historical_pairs_remain_trainable_offline(self):
        data = report("Reef course","Ecology book","Ecology tour","Optics book","Optics lab")
        for e in data["evidence"]:
            e["source"] = "photos"
        raw = receipts._json(bound(data, direct("specialty","marine ecology",1,"diagnostic",parent="ecology"),
                direct("topic","ecology",2), direct("topic","ecology",3),
                direct("topic","optics",4), direct("topic","optics",5))).encode()
        digest = sha256(raw).hexdigest()
        with TemporaryDirectory() as tmp, patch.dict(os.environ, WRITTEN_TOPIC_PAIR_OWNERS=OWNER):
            with self.assertRaises(ValueError):
                card_delivery.sealed(raw,digest,Path(tmp),lambda:None,(),"refresh",owner=OWNER)
            for stage in ("sealed",):
                deck, view = card_delivery.sealed(raw,digest,Path(tmp),lambda:None,(),stage,owner=OWNER)
                by_name = {c["subject"]: c for c in deck}
                self.assertEqual(set(by_name), {"ecology", "marine ecology", "optics"})
                self.assertEqual({c["strength"] for c in deck},{"strong"})
                self.assertFalse(any(r.get("comparison_only") for r in view["ontology"]["rows"]))
                self.assertFalse(any("topic_pair" in c or "topic_pair" in c["_trace"] for c in deck))
                child = receipts.bind(by_name["marine ecology"],OWNER,IMPORT,REV,digest)
                self.assertEqual(child["requires_yes"], by_name["ecology"]["id"])
                self.assertNotIn(by_name["marine ecology"], delivery.visible_questions(deck, {}))
            comparison = deepcopy(view)
            compared = next(r for r in comparison["ontology"]["rows"] if r["question_id"] == child["id"])
            compared["comparison_only"] = True
            with patch.object(card_delivery.policy, "select", return_value=comparison), self.assertRaises(ValueError):
                card_delivery.sealed(raw,digest,Path(tmp),lambda:None,(),owner=OWNER)
            detached = deepcopy(deck)
            child = next(c for c in detached if c["form"] == "specialty")
            del child["requires_yes"], child["_trace"]["policy"]["requires_yes"]
            with self.assertRaises(ValueError):
                card_delivery.validate(detached)

            # Reconstruct an old comparison receipt offline. It can support
            # historical feedback without being eligible for re-publication.
            historical = pairs.arrange(deepcopy(deck), OWNER)
            snapshot = receipts.digest(historical)
            for c in historical:
                if "topic_pair" in c:
                    c["_trace"]["policy"].pop("requires_yes", None)
                    c["_trace"].update(topic_pair=c["topic_pair"], pair_snapshot=snapshot)
            with self.assertRaises(ValueError):
                card_delivery.validate(historical)
            wire = {pairs.level(c):receipts.bind(c,OWNER,IMPORT,REV,digest) for c in historical}
            self.assertNotIn("topic_pair",wire["parent"])
            self.assertEqual(len(wire["child"]["provenance"]["records"]),1)
            self.assertEqual(len(wire["parent"]["provenance"]["records"]),2)
            db = database([response(wire["parent"],"no"),response(wire["child"],"yes")])
            labels, audit = feedback.collect(db,{"p":permission()},"development")
            self.assertEqual(audit["topic_pairs"],{"only_child":1})
            self.assertEqual(len(labels),2)
            self.assertTrue(all(x["card"]["source_families"] == 1 for x in labels))
            self.assertEqual(learning.train(labels)["topic_levels"]["child"]["interest"]["labels"],1)
            other = deepcopy(labels)
            other[0]["card"]["pair_delivery"] = "b"*64
            self.assertEqual(pairs.outcomes(other),{"partial":2})

    def test_sealed_preserves_gates_and_training_exclusions(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, WRITTEN_TOPIC_PAIR_OWNERS=OWNER):
            project = SimpleNamespace(project="fixture",owner=OWNER,root=Path(tmp))
            data = report("biology","botany")
            for row in data["evidence"]:
                row["source"] = "youtube"
            raw = receipts._json(bound(data, direct("topic","biology",1),
                direct("specialty","botany",2,"diagnostic",parent="biology"))).encode()
            digest = receipts.sha256(raw).hexdigest()
            deck, _ = card_delivery.sealed(raw, digest, project.root, lambda:None, (), owner=OWNER)
            self.assertEqual([c["subject"] for c in deck], ["biology", "botany"])
            self.assertEqual(deck[1]["requires_yes"], deck[0]["id"])
            self.assertEqual(deck[1]["_trace"]["policy"]["requires_yes"], deck[0]["id"])
            for c in deck:
                self.assertNotIn("topic_pair", c)
                self.assertNotIn("topic_pair", c["_trace"])
                wire = receipts.bind(c,OWNER,IMPORT,REV,digest)
                self.assertIsNone(feedback.project(response(wire),"p",permission()))
