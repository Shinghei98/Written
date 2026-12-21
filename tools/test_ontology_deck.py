"""One fictional inventory. No model, saved deck, training data or network."""
from copy import deepcopy
from datetime import date
import json
from unittest import TestCase
from unittest.mock import patch

import concise_questions
import conditional_questions
import ontology_deck
import topic_pairs
from written_ontology.question_concepts import question_id
from written_ontology.v1 import Packet, Proposition, Store, cards, catalogue, scoring
from written_ontology.v1.claims import digest


DAY = date(2030, 6, 20)


def inventory(count):
    return dict(synthetic=True,
                claims=[dict(id=f"c{i}", kind="interest", label=f"Reviewed claim {i}",
                             ids=[f"e{i}"], confidence="tentative", reason="Private rationale")
                        for i in range(count)],
                evidence=[dict(id=f"e{i}", event=f"private-event-{i}", source="photos",
                               action="Saved image", date="2030-05", context=f"Private clue {i}")
                          for i in range(count)])


def proposal(form, name, i, *, parents=(), **fields):
    category = dict(group="artist", solo="artist", specialty="topic").get(form, form)
    text, intent = concise_questions.wording(dict(category=category, subject=name))
    q = dict(id=question_id(text), form=form, category=category, question=text, intent=intent,
             claim_ids=[f"c{i}"], evidence_ids=[f"e{i}"], reason="Private rationale",
             subject=name, domain="", parents=[p["subject"] for p in parents],
             basis="inferred", confidence="tentative", dimensions={"specificity": "medium"})
    if category == "artist":
        q["artist_type"] = form
    if len(parents) > 1:
        q["requires_any_yes"] = [p["id"] for p in parents]
    elif parents:
        q["requires_yes"] = parents[0]["id"]
    return dict(q, **fields)


def select(questions, data, owner="reader", **kwargs):
    return ontology_deck.select(questions, data, as_of=DAY, owner=owner, **kwargs)


class OntologyDeck(TestCase):
    def test_only_direct_citations_score_and_packet_preserves_review_scope(self):
        data = inventory(5)
        data["claims"][0]["ids"] += ["e1", "e2"]
        data["evidence"][1].update(event="private-event-0", action="Booking recorded")
        data["evidence"][2]["action"] = "Unverified AI interpretation"
        q = proposal("city", "Lake City", 0, evidence_ids=["e0", "e1", "e2"],
                     _review_evidence_ids=[e["id"] for e in data["evidence"]])
        before = deepcopy((q, data))
        with patch.object(scoring, "_rank_inventory", wraps=scoring._rank_inventory) as rank:
            (card,), audit = select([q], data)
        self.assertEqual(before, (q, data))
        self.assertTrue(rank.call_args.kwargs["freeze"])
        self.assertEqual(card["evidence_ids"], q["evidence_ids"])
        self.assertNotIn("inherit_ids", card)
        self.assertNotIn("_review_evidence_ids", card)
        row, = audit["rows"]
        self.assertEqual([v["id"] for v in row["contributions"]], ["e1"])
        self.assertEqual(row["direct_ids"], ["e0", "e1"])
        self.assertEqual(row["direct_episodes"], 1)
        self.assertAlmostEqual(sum(map(abs, row["feature_credit"].values())), 1.)
        self.assertEqual(row["episodes"], 1)
        self.assertEqual(row["action"], "visited")
        trace = card["ontology_trace"]
        self.assertTrue(all(row[k] == value for k, value in trace.items()))
        self.assertEqual(trace["weights_sha256"], scoring.Weights(True).version)
        self.assertEqual(trace["selection_version"], cards.POLICY)
        self.assertEqual(trace["ontology_version"], catalogue.VERSION)
        for private in ("Private", "private-event", "Lake City", "reader"):
            self.assertNotIn(private, json.dumps(audit))
        data["evidence"][4]["context"] = "A revised uncited observation in the same panel"
        (revised,), _ = select([q], data)
        later = revised["ontology_trace"]
        self.assertEqual(later["proposition"], trace["proposition"])
        self.assertEqual(later["support"], trace["support"])
        self.assertNotEqual(later["receipt_sha256"], trace["receipt_sha256"])

    def test_rejects_missing_foreign_or_withheld_input(self):
        q = proposal("topic", "Ecology", 0)
        for field in (dict(excluded=True), dict(hidden=True), dict(revoked=True),
                      dict(owner="other"), dict(synthetic=False), dict(source="user")):
            data = inventory(2)
            data["evidence"][0].update(field)
            with self.subTest(field=field), self.assertRaises(ValueError):
                select([q], data)
        for field in (dict(evidence_ids=["e0", "e1"]), dict(_review_evidence_ids=["e1"]),
                      dict(evidence_ids=["e0", "e1"], inherit_ids=["c1"], _review_evidence_ids=["e0"]),
                      dict(_review_evidence_ids=["e0", "e0"]), dict(claim_ids=["c8"])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                select([dict(q, **field)], inventory(2))

    def test_importance_orders_cards_without_retiring_similar_subjects(self):
        data = inventory(4)
        data["evidence"][0]["date"] = "2005-01"
        common = [proposal("creator", f"Creator {i}", i, domain="Visual arts") for i in range(4)]
        common[2]["dimensions"]["specificity"] = "high"
        common[3]["domain"] = "Performing arts"
        selected, audit = select(common, data)
        self.assertEqual([q["subject"] for q in selected[:1]], ["Creator 2"])
        self.assertCountEqual([q["id"] for q in selected], [q["id"] for q in common])
        self.assertTrue(all(r["selected"] and r["outcome"] == "ask" for r in audit["rows"]))
        self.assertEqual(select(common, data), (selected, audit))

    def test_weak_question_survives_but_review_only_and_no_direct_support_do_not(self):
        data = inventory(5)
        data["evidence"][1]["action"] = "Cancelled entry"
        data["evidence"][2]["action"] = "said"
        for i in (3, 4):
            data["claims"][i]["ontology"] = dict(term=f"Named subject {i}", type="concept",
                relationship="interest", basis="inferred", action="", domain="Music", parent="Folk")
        data["claims"][4]["ontology"]["relationship"] = "dislike"
        questions = [proposal("topic", "Folk", 0, _inferred=True),
                     proposal("creator", "North", 1),
                     proposal("topic", "Weaving", 2, basis="reported", confidence="supported"),
                     proposal("topic", "Studio", 2, dimensions={"rival":"high", "specificity":"low"})]
        selected, audit = select(questions, data)
        self.assertCountEqual([q["subject"] for q in selected], ["Weaving", "Folk", "Studio"])
        self.assertEqual(audit["links"], [])
        self.assertCountEqual([r["decision"] for r in audit["rows"]],
            ["ready", "review_only", "ready", "no_direct_support", "ready"])
        extra, = [r for r in audit["rows"] if r["question_id"] is None]
        self.assertEqual(extra["claim_ids"], ["c3"])

    def test_music_graph_corrects_order_without_manufacturing_votes(self):
        data = inventory(5)
        folk, jazz = [proposal("genre", name, i) for i, name in enumerate(("Folk", "Jazz"))]
        band = proposal("group", "North Owls", 2, parents=[folk, jazz])
        with self.assertRaises(ValueError):
            select([folk, jazz, dict(band, auto_verify_ids=["c4"], evidence_ids=["e2","e4"])], data)
        artist = proposal("solo", "Singer", 3, parents=[folk])
        with self.assertRaises(ValueError):
            select([folk, jazz, band, artist], data)
        del band["requires_any_yes"], artist["requires_yes"]
        with patch.object(Store, "respond", side_effect=AssertionError("Fabricated vote")):
            selected, audit = select([band, artist, folk, jazz], data)
        self.assertEqual(len(conditional_questions.visible_questions(selected, {})), 2)
        opened = conditional_questions.visible_questions(selected, {folk["id"]:"no", jazz["id"]:"no"})
        self.assertCountEqual([q["id"] for q in opened], [band["id"], artist["id"]])
        self.assertTrue(all(q["ontology_trace"]["decision"] == "ready" for q in opened))
        self.assertEqual([e["relation"] for e in audit["links"]], ["classified_as"] * 3)
        by_id = {r["question_id"]: r for r in audit["rows"]}
        self.assertEqual(by_id[band["id"]]["direct_ids"], ["e2"])
        broad = by_id[folk["id"]]
        self.assertEqual((broad["decision"], broad["outcome"], broad["selected"]),
                         ("review_only", "internal", False))
        self.assertEqual((broad["episodes"], broad["direct_episodes"]), (3, 1))
        self.assertEqual({v["id"] for v in broad["contributions"]}, {"e0", "e2", "e3"})
        self.assertTrue(any(v["path"] == ["classified_as"] for v in broad["contributions"]))
        with self.assertRaises(ValueError):
            select([folk, jazz, dict(band, parents=["Rock", "Jazz"])], data)

    def test_specialty_requires_distinct_support_or_opt_in_comparison(self):
        data = inventory(2)
        parent = proposal("topic", "Ecology", 0)
        child = proposal("specialty", "Marine ecology", 1, parents=[parent],
                         dimensions={"specificity":"high"})
        selected, audit = select([child, parent], data)
        self.assertEqual([q["id"] for q in selected], [parent["id"]])
        self.assertEqual(selected[0]["ontology_trace"]["episodes"], 2)
        self.assertEqual([m["decision"] for m in audit["rows"] if not m["selected"]], ["broad_only"])
        self.assertEqual(audit["links"][0]["relation"], "is_a_type_of")
        study, review = select([child, parent], data, study=True)
        self.assertEqual([r["question_id"] for r in review["rows"] if r["comparison_only"]],
                         [child["id"]])
        paired = topic_pairs.arrange(study, "participant")
        self.assertCountEqual([topic_pairs.level(q) for q in paired], ["parent", "child"])
        child["confidence"] = "supported"
        # A confidence label cannot supply missing contextual review.
        self.assertEqual([q["id"] for q in select([child, parent], data)[0]], [parent["id"]])
        child.update(confidence="tentative", _readings={"e1":"diagnostic"})
        data["evidence"][1]["event"] = data["evidence"][0]["event"]
        selected, _ = select([child, parent], data)
        self.assertEqual(selected[0]["ontology_trace"]["episodes"], 1)
        self.assertEqual(selected[1]["requires_yes"], selected[0]["id"])
        self.assertFalse(conditional_questions.visible_questions(selected, {parent["id"]:"no"}))
        replay, audit = select([child, dict(parent, _inferred=True)], data)
        self.assertEqual(replay, selected)
        self.assertEqual({r["decision"] for r in audit["rows"]}, {"ready", "conditional"})

    def test_canonical_identity_preserves_action_and_owner_scope(self):
        questions = [proposal("book", "Paper Clouds", 0), proposal("screen", "Paper Clouds", 1),
                     proposal("game", "Paper Clouds", 2), proposal("book", "PAPER CLOUDS", 0)]
        data = inventory(3)
        data["synthetic"] = False
        with patch.object(scoring, "_rank_inventory", wraps=scoring._rank_inventory) as rank:
            selected, audit = select(questions, data)
        self.assertEqual(len(rank.call_args.kwargs["eligible_packets"]), 3)
        self.assertEqual(len(selected), 3)
        self.assertEqual(len(audit["duplicates"]), 1)
        self.assertEqual({m["action"] for m in audit["rows"]}, {"read", "watched", "played"})
        self.assertEqual(len({m["proposition"] for m in audit["rows"]}), 3)
        _, other = select(questions, data, owner="second")
        self.assertTrue({m["proposition"] for m in audit["rows"]}.isdisjoint(
            {m["proposition"] for m in other["rows"]}))

    def test_creator_group_needs_an_exact_match_and_an_annotation_cannot_supply_edges(self):
        data = inventory(2)
        for c in data["claims"]:
            c["ontology"] = dict(term="Ink STUDIO", type="group", domain="Visual arts",
                                 relationship="interest", basis="inferred", action="", parent="Printmaking")
        exact = proposal("creator", "Ink Studio", 0)
        other = proposal("creator", "Ink Studio North", 1)
        _, audit = select([exact, other], data)
        self.assertEqual({r["question_id"]: r["type"] for r in audit["rows"]},
                         {exact["id"]: "group", other["id"]: "person"})
        self.assertFalse(audit["links"])

    def test_same_term_cannot_invent_a_prerequisite_in_a_stored_batch(self):
        with Store(synthetic=True) as store:
            store.register("term", "activity", "Weaving", seed=True)
            packet = Packet("reader", "fixture", [dict(inventory(1)["evidence"][0],
                            owner="reader", synthetic=True)], allowed_sources={"photos"}, synthetic=True)
            tried = Proposition("term", "experience", "tried")
            likes = Proposition("term", "interest")
            for claim, question in ((tried, "Have you ever tried weaving?"), (likes, "Are you interested in weaving?")):
                store.record(packet, claim, ["e0"], reason="Saved image", question=question,
                             value="Resolve participation or taste.")
            rows, _, selected = cards.Deck(store, "reader", as_of=DAY).schedule()
            self.assertCountEqual(selected, [tried.key("reader"), likes.key("reader")])
            self.assertEqual(rows[likes.key("reader")]["decision"], "ready")

    def test_conditional_and_frozen_support_share_one_receipt(self):
        data = inventory(2)
        data["evidence"][0].update(event=None, date=None)
        q = proposal("activity", "weaving", 0)
        like = dict(q, intent="activity_preference", question="Do you enjoy weaving?",
                    id=question_id("Do you enjoy weaving?"), requires_yes=q["id"])
        schedule = cards.Deck.schedule

        def check(deck, **kwargs):
            rows, scores, ordered = schedule(deck, **kwargs)
            for key, choice in ordered.items():
                frozen = scoring.prediction(deck.store, deck.owner, choice["origin"])
                self.assertEqual(digest(frozen), digest(scores[key]))
                self.assertEqual(choice["score"], digest(frozen))
                self.assertIsNone(rows[key]["answer"])
                self.assertEqual(rows[key]["ask"], key == next(iter(ordered)))
            self.assertEqual(deck.store.db.execute("SELECT count(*) FROM feedback").fetchone()[0], 0)
            return rows, scores, ordered

        with patch.object(cards.Deck, "schedule", new=check):
            selected, audit = select([like, q], data)
        self.assertEqual([m["intent"] for m in selected], ["activity_experience", "activity_preference"])
        self.assertEqual([r["episodes"] for r in audit["rows"]], [0, 0])
        self.assertEqual(audit["links"], [])
