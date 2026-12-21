"""Synthetic swipe events. Never read a live account or a saved pilot."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json

import card_learning as cl
import learn_cards as cli
from written_ontology.question_concepts import concept_key, question_id


def card(text, family="field", category="topic", intent="concept_preference", **extra):
    return dict(id=question_id(text), concept=concept_key(text), family=family, category=category,
                intent=intent, dimensions=dict.fromkeys(cl.DIMENSIONS, "unknown"), events=None,
                evidence=cl.digest([text]), **extra)


def review(person, *cards, visit="a", synthetic=True):
    deck = dict(cards=list(cards), version="fixture", sources=["photos"],
                fingerprint=cl.digest([person, visit]))
    return cl.freeze(deck, person, visit, synthetic=synthetic)


def event(run, answer, i=0, day=1, **other):
    row = dict(receipt=run["receipt"], participant=run["participant"], import_id=run["import_id"],
               question_id=run["deck"]["cards"][i]["id"], origin="live", response=answer,
               answered_at=f"2026-01-{day:02d}T12:00:00Z")
    return dict(row, **other)


def collect(runs, swipes):
    roster = {r["participant"]:dict(split="development") for r in runs}
    return cl.collect(runs, swipes, roster, synthetic=True)[0]


class Feedback(TestCase):
    def setUp(self):
        self.a = card("Do you like geology?")
        self.b = card("Do you like mosaics?", "activity")
        self.c = card("Do you like ecology?")
        self.run = review("one", self.a, self.b, self.c)

    def test_retries_edits_new_wording_ties_and_withdrawal(self):
        again = review("one", card("Are you interested in geology?"), visit="b")
        runs = [self.run, again]
        first = event(self.run, "yes")
        change = event(again, "no", day=3, origin="edit")
        rows = [first, change, first, change]
        got = collect(runs, rows)
        self.assertEqual([r["response"] for r in got], ["no"])
        self.assertEqual(got, collect(runs[::-1], rows[::-1]))
        self.assertEqual(collect(runs, rows + [event(again,"yes",day=3)]), [])
        self.assertEqual(collect(runs, rows + [event(again,"withdraw",day=4)]), [])

    def test_no_laundering_of_unanswered_or_automatic_responses(self):
        for origin in ("backfill", "auto", "inherit", "inferred"):
            self.assertFalse(collect([self.run], [event(self.run,"yes",origin=origin)]))
        for answer in ("hidden", "skip", None, "unanswered"):
            self.assertFalse(collect([self.run], [event(self.run, answer)]))
        for attr in ("participant","import_id","question_id","concept_key","receipt"):
            self.assertFalse(collect([self.run], [event(self.run,"yes", **{attr:"different"})]))
        changed = deepcopy(self.run)
        changed["deck"]["cards"][0]["events"] = 4
        with self.assertRaises(ValueError):
            collect([changed], [event(self.run,"yes")])

    def test_neutral_is_unknown_preference_no_is_a_substantive_reply(self):
        events = [event(self.run,"neutral"), event(self.run,"no",1)]
        data = collect([self.run],events)
        self.assertCountEqual([(cl.target(x,"non_neutral"),cl.target(x,"interest"))
                               for x in data], [(0,None),(1,0)])
        model = cl.train(data)
        self.assertEqual(model["heads"]["interest"]["labels"], 1)
        self.assertFalse(model["heads"]["non_neutral"]["weights"])
        # A personal update applies to the next same-family card only.
        next_card, = cl.recommend(self.run, data, model)
        self.assertLess(next_card["non_neutral"], 0.5)
        self.assertEqual(next_card["interest"], 0.5)
        other, = cl.recommend(review("two",self.c), data, model)
        self.assertEqual(other["non_neutral"], 0.5)

    def test_experience_parent_and_taste_child(self):
        root = card("Have you ever tried paddling?", "activity","activity","activity_experience")
        child = card("Do you enjoy paddling?", "activity","activity","activity_preference",
                     requires_yes=root["id"])
        run = review("one", root, child)
        orphan = event(run, "yes",1,day=2)
        self.assertEqual(collect([run],[orphan]), [])
        future_yes = event(run, "yes",day=3)
        self.assertEqual(len(collect([run],[future_yes,orphan])),1)
        later = review("one", root, child, visit="b")
        self.assertEqual(len(collect([run,later],[event(later,"yes",day=4),orphan])),1)
        parent = event(run, "yes")
        labels = collect([run],[parent])
        self.assertIsNone(cl.target(labels[0],"interest"))
        self.assertEqual(cl.recommend(run, labels, cl.train(labels))[0]["id"],child["id"])
        answers = [parent, orphan]
        self.assertEqual(len(collect([run],answers)), 2)
        labels = collect([run],answers+[event(run,"no",day=3,origin="edit")])
        self.assertEqual(len(labels),1)
        self.assertEqual(cl.recommend(run,labels,cl.train(labels)),[])

    def test_experience_and_taste_have_independent_truth_targets_and_uncertainty(self):
        fact = card("Have you ever tried archery?", "activity","activity","activity_experience")
        taste = card("Do you enjoy archery?", "activity","activity","activity_preference",
                     requires_yes=fact["id"])
        runs = [review(p, fact, taste) for p in ("a", "b", "c")]
        answers = [event(r, "yes") for r in runs] + [
            event(r, response, 1, day=2) for r,response in zip(runs, ("no", "no", "neutral"))]
        labels = collect(runs, answers)
        candidate = cl.train(labels)
        heads = candidate["heads"]
        self.assertEqual({task:h["fitted_labels"] for task,h in heads.items()},
                         {"non_neutral":6, "interest":2, "experience":3})
        self.assertGreater(cl.predict(heads["experience"], fact), 0.5)
        self.assertLess(cl.predict(heads["interest"], taste), 0.5)
        self.assertNotIn("intent/activity_preference", heads["experience"]["weights"])
        self.assertNotIn("intent/activity_experience", heads["interest"]["weights"])
        next_card, = cl.recommend(review("d", fact, taste), labels, candidate)
        self.assertIn("experience", next_card)
        self.assertNotIn("interest", next_card)
        self.assertTrue(all(cl.target(label, "experience") is None for label in labels
                            if label["response"] == "neutral" or label["card"] == taste))

    def test_one_person_can_contribute_labels_without_fitting_a_shared_model(self):
        run = review("one",card("Have you ever read Arden?", "book","book","book_experience"))
        labels = collect([run],[event(run,"no")])
        head = cl.train(labels)["heads"]["experience"]
        self.assertEqual((head["labels"],head["fitted_labels"]), (1,0))
        self.assertEqual(cl.target(labels[0],"experience"),0)
        self.assertIsNone(cl.target(labels[0],"interest"))

    def test_duplicate_person_under_different_split_is_rejected(self):
        alias = cl.freeze(self.run["deck"], "two", "b", synthetic=True)
        roster = {"one":dict(split="development"), "two":dict(split="evaluation")}
        with self.assertRaisesRegex(ValueError,"multiple participants"):
            cl.collect([self.run,alias],[],roster,synthetic=True)

    def test_one_person_cannot_set_a_shared_family_weight(self):
        other = review("two",self.b)
        labels = collect([self.run,other],[event(self.run,"yes"),event(other,"no")])
        head = cl.train(labels)["heads"]["interest"]
        self.assertNotIn("family/field", head["weights"])
        self.assertNotIn("family/activity", head["weights"])

    def test_permission_applies_to_whole_run(self):
        run = review("one", self.a, synthetic=False)
        permit = dict(purpose="training", sources=["photos"])
        grant = dict(split="development", collaborator=True, card_training=True,
                     inputs={run["deck"]["fingerprint"]:permit})
        args = ([run],[event(run,"yes")])
        self.assertEqual(len(cl.collect(*args,{"one":grant})[0]),1)
        for bad in ({},dict(grant,collaborator=False),dict(grant,card_training=False),
                    dict(grant,inputs={})):
            self.assertFalse(cl.collect(*args,{"one":bad})[0])
        self.assertFalse(cl.allowed(self.run,grant))
        permit["purpose"] = "internal_recall"
        self.assertFalse(cl.allowed(run, grant))
        permit["purpose"] = "training"
        for source in ("unknown", "spotify", "youtube", "personal_youtube", "google_calendar"):
            permit["sources"] = ["photos", source]
            self.assertFalse(cl.allowed(run,grant))

    def test_repeated_concept_model_uses_independent_people(self):
        runs = [review(p,self.a,self.b) for p in ("one","two","three")]
        swipes = [s for r in runs for s in (event(r,"neutral"),event(r,"no",1))]
        labels = collect(runs, swipes)
        model = cl.train(labels)
        self.assertEqual(model,cl.train(collect(runs[::-1], swipes[::-1] * 4)))
        head = model["heads"]["non_neutral"]
        self.assertEqual(head["shared"][self.a["concept"]], {"neutral":3})
        self.assertEqual(model["heads"]["interest"]["shared"], {})
        self.assertLess(cl.predict(head,self.a),cl.predict(head,self.b))
        new = review("four", self.a, self.b)
        self.assertEqual([r["id"] for r in cl.recommend(new,labels,model)],
                         [self.b["id"],self.a["id"]])
        reduced = cl.train(collect(runs[:2],swipes))
        self.assertFalse(reduced["heads"]["non_neutral"]["shared"])
        self.assertNotIn("geology",json.dumps(model))

    def test_receipt_import_is_idempotent_and_omits_text(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            roster_path = folder/("roster"+cli.SUFFIX)
            cli.write(roster_path, {"one":{"split":"development"}})
            cli.register(folder,self.run)
            yes = dict(event(self.run,"yes"),question="A private question")
            result = cli.receive(folder,[yes,yes],synthetic=True)
            self.assertEqual(cli.receive(folder,[yes],synthetic=True),result)
            path = folder/("responses"+cli.SUFFIX)
            self.assertEqual(len(cli.load(path)),1)
            self.assertNotIn("private",path.read_text())
            with self.assertRaises(ValueError):
                cli.receive(folder,[dict(yes,receipt="wrong")],synthetic=True)
            self.assertEqual(len(cli.load(path)),1)
            cli.write(roster_path,{"one":{"split":"evaluation"}})
            with self.assertRaises(ValueError):
                cli.refresh(folder,synthetic=True)
            cli.write(roster_path,{})
            empty = cli.refresh(folder,synthetic=True)
            self.assertEqual(empty["tasks"]["interest"]["labels"],0)
            self.assertFalse(cli.load(folder/("shadow"+cli.SUFFIX))["queues"])

    def test_volume_does_not_outvote_another_person(self):
        many = review("one", *[card(f"Do you like example {i}?") for i in range(12)])
        single = review("two", self.a)
        rows = collect([many,single],[event(many,"yes",i) for i in range(12)] + [event(single,"no")])
        head = cl.train(rows)["heads"]["interest"]
        self.assertAlmostEqual(cl.predict(head,self.a),0.5)

    def test_demo_and_person_split(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            result = cli.example(folder)
            sha = result["revised"]["sha256"]
            self.assertNotEqual(sha,result["previous"])
            self.assertEqual(result["revised"]["tasks"]["interest"],dict(people=4,labels=9))
            path = folder/("responses"+cli.SUFFIX)
            rows = cli.load(path)
            rows[-2]["response"] = "yes"  # held-out reviewer
            cli.write(path, rows)
            self.assertEqual(cli.refresh(folder, synthetic=True)["sha256"],sha)
            self.assertNotEqual(cli.refresh(folder, synthetic=True, evaluate_sha=sha),result["evaluation"])
            with self.assertRaises(ValueError):
                cli.refresh(folder)
            rows[-1]["response"] = "yes"  # development correction
            cli.write(path, rows)
            with self.assertRaises(ValueError):
                cli.refresh(folder, synthetic=True, evaluate_sha=sha)
