"""Fictional direct responses. No network, model or prior user state."""
from unittest import TestCase
from unittest.mock import patch

import direct_claims
import live_card_policy as policy
import run_sol_analysis as sol
from test_live_card_policy import report


def direct(target, name, rank, role="targeted", enjoyment="context", parent=""):
    evidence = [dict(role=role, ids=[1])]
    if enjoyment != "context":
        evidence.append(dict(role="enjoyment_" + enjoyment, ids=[1]))
    original = name if target in policy._PUBLIC and not policy.public_names.non_latin(name) else ""
    return rank, dict(target=target, name=name, original=original, parent=parent, evidence=evidence,
                      reason="A chosen activity, possibly a gift.")


def bound(data, *reviews):
    """All findings cite positions within the same global request."""
    from test_composition_contract import packet
    rows = [dict(finding, evidence=[dict(group, ids=[rank]) for group in finding["evidence"]])
            for rank, finding in reviews]
    return packet(data["evidence"], *rows)[0]


def select(data, *reviews):
    return policy.select(bound(data, *reviews), owner="fixture")


class DirectPooling(TestCase):
    def test_weak_choices_pool_once_and_keep_both_bindings(self):
        data = report("Class booking", "Supplies")
        data["evidence"][0].update(source="google_calendar", action="Booking recorded")
        data["evidence"][1].update(source="amazon", action="Ordered")
        first, second = [direct("activity", "making ceramics", i, "indirect") for i in (1, 2)]
        for row in (first, second):
            single, = select(data, row)["questions"]
            self.assertEqual((single["strength"], single["confidence"]), ("weak","tentative"))
        with patch.object(policy.diagnosticity, "evaluate_roles",
                          wraps=policy.diagnosticity.evaluate_roles) as assess:
            result = select(data, first, second)
            assess.assert_called_once()
        q, = result["questions"]
        self.assertEqual(q["signal"], "convergent")
        self.assertEqual(q["counts"]["events"], 2)
        self.assertEqual(q["evidence_ids"], ["e1", "e2"])
        self.assertNotIn("additional_reviews", q)
        self.assertEqual(q["claim_ids"], ["c1", "c2"])
        for event in (None, data["evidence"][0]["event"]):
            data["evidence"][1]["event"] = event
            question, = select(data, first, second)["questions"]
            self.assertEqual(question["counts"]["events"], 1)
            self.assertEqual(question["strength"], "weak")

    def test_duplicate_reviews_and_photos_from_one_outing_cannot_add_votes(self):
        data = report("Ceramics class", "Ceramics class")
        for e in data["evidence"]:
            e.update(source="photos", action="Camera capture", event="one-class", date="2025-05-03")
        a, b = [direct("activity", "making ceramics", i) for i in (1, 2)]
        single, = select(data, a)["questions"]
        repeated, = select(data, a, a, b, b)["questions"]
        self.assertEqual(repeated["evidence_ids"], ["e1", "e2"])
        self.assertEqual(repeated["counts"]["events"], 1)
        self.assertEqual(repeated["strength"], "moderate")
        self.assertEqual(repeated["ontology_trace"]["support"], single["ontology_trace"]["support"])
        disagreement = direct("activity", "making ceramics", 1, "against")
        self.assertFalse(select(data, a, a, disagreement)["questions"])

    def test_same_event_counterevidence_neutralizes_only_that_event(self):
        data = report("Sailing booking", "Cancellation", "A later outing")
        data["evidence"][0].update(action="Booking recorded", event="cancelled")
        data["evidence"][1].update(action="Cancelled entry", event="cancelled")
        first = direct("activity", "sailing", 1)
        second = direct("activity", "sailing", 2, "context")
        third = direct("activity", "sailing", 3, "diagnostic")
        for pair in ((first, second), (second, first)):
            self.assertFalse(select(data, *pair)["questions"])
            result = select(data, *pair, third)
            q, = result["questions"]
            self.assertEqual((q["confidence"], q["counts"]["events"]), ("tentative", 1))
            trace, = result["ontology"]["rows"]
            self.assertEqual(trace["diagnosticity"]["roles"],
                             {"e1": "context", "e2": "against", "e3": "diagnostic"})
            self.assertEqual([v["id"] for v in trace["contributions"]], ["e3"])

    def test_experience_and_enjoyment_use_their_own_readings(self):
        for form, name in (("activity", "sailing"), ("game", "Orchard Gate")):
            data = report(name, name, name)
            data["evidence"][1]["action"] = "Searched"
            attempt = direct(form, name, 1, "diagnostic")
            self.assertEqual(len(select(data, attempt)["questions"]), 1)
            choices = [direct(form, name, i, "context", "indirect") for i in (2, 3)]
            result = select(data, attempt, *choices)
            tried, liked = result["questions"]
            self.assertEqual(liked["requires_yes"], tried["id"])
            self.assertEqual((tried["signal"], liked["signal"]), ("targeted", "convergent"))
            self.assertEqual({r["relationship"]: {v["id"] for v in r["contributions"]}
                              for r in result["ontology"]["rows"]},
                             {"experience": {"e1"}, "interest": {"e2", "e3"}})

    def test_identical_work_titles_keep_reading_and_watching_separate(self):
        data = report("Copper Meadows", "Copper Meadows")
        result = select(data, direct("book", "Copper Meadows", 1), direct("screen", "Copper Meadows", 2))
        self.assertEqual({r["action"]: r["direct_ids"] for r in result["ontology"]["rows"]},
                         {"read": ["e1"], "watched": ["e2"]})

    def test_direct_readings_cannot_restore_ineligible_evidence(self):
        rows = [direct("topic", "botany", i, "diagnostic") for i in (1, 2)]
        for flag in ("excluded", "synthetic", "hidden", "revoked", "owner"):
            data = report("Botany", "Botany")
            data["evidence"][1][flag] = "another" if flag == "owner" else True
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                select(data, *rows)
        data = report("Botany", "Botany")
        data["evidence"][1]["action"] = "Unverified AI interpretation"
        trace, = select(data, *rows)["ontology"]["rows"]
        self.assertEqual(trace["direct_ids"], ["e1"])
        self.assertEqual(trace["direct_episodes"], 1)

    def test_artist_independent_of_genre_does_not_promote_private_detail(self):
        data = report("Cloud Owls", "Folk", "Cloud Owls", "Cloud Owls")
        genre = direct("genre", "Folk", 2)
        group = direct("group", "Cloud Owls", 1, parent="Folk")
        detail = direct("interest_character", "Cloud Owls", 3, "diagnostic")
        independent, = select(data, group, detail)["questions"]
        self.assertEqual(independent["evidence_ids"], ["e1"])
        result = select(data, group, genre, detail, direct("group", "Cloud Owls", 4))
        child, = result["questions"]
        parent, = [r for r in result["ontology"]["rows"] if r["form"] == "genre"]
        self.assertNotIn("requires_yes", child)
        self.assertEqual(child["evidence_ids"], ["e1", "e4"])
        self.assertEqual(parent["direct_ids"], ["e2"])

    def test_specialty_distinction_uses_only_its_own_reviewed_choices(self):
        data = report("Ecology", "Reef study", "Tidal pools")
        parent = direct("topic", "ecology", 1)

        def child(i, role="targeted"):
            return direct("specialty", "marine ecology", i, role, parent="ecology")

        for rows, expected in (((child(2),), 1), ((child(2, "diagnostic"),), 2),
                               ((child(2, "indirect"),), 1), ((child(2, "context"),), 1),
                               ((child(2), child(3)), 1), ((child(2), child(2)), 1)):
            self.assertEqual(len(select(data, parent, *rows)["questions"]), expected)
        data["evidence"][2]["event"] = data["evidence"][1]["event"]
        root, follow = select(data, parent, child(2), child(3,"diagnostic"))["questions"]
        self.assertEqual(follow["requires_yes"], root["id"])
        self.assertEqual(follow["counts"]["events"], 1)

    def test_places_are_visits_and_character_interests_are_private(self):
        for kind in policy.catalogue.TYPES:
            with self.subTest(kind=kind):
                data = report("North Point")
                if kind == "place":
                    self.assertNotIn("interest_place", policy.ontology_deck._FORMS)
                    card, = select(data, direct("city", "North Point", 1, "indirect"))["questions"]
                    self.assertEqual(card["question"], "Have you ever been to North Point?")
                    continue
                result = select(data, direct("interest_" + kind, "North Point", 1, "indirect"))
                trace, = result["ontology"]["rows"]
                self.assertEqual((trace["type"], trace["relationship"]), (kind, "interest"))
                self.assertEqual(len(result["questions"]), int(kind != "character"))
                if result["questions"]:
                    self.assertEqual(result["questions"][0]["strength"], "weak")

    def test_distinct_public_event_actions_are_not_automatic_answers(self):
        result = select(report("City Cup", "City Cup", "City Cup"),
            direct("attended","City Cup",1,"indirect"), direct("participated","City Cup",2,"indirect"),
            direct("interest_event","City Cup",3,"indirect"))
        self.assertCountEqual([q["question"] for q in result["questions"]],
            ["Have you ever attended City Cup?", "Have you ever participated in City Cup?",
             "Are you interested in City Cup?"])
        self.assertEqual({r["action"] for r in result["ontology"]["rows"]}, {"attended","participated",""})

    def test_invalid_genre_cannot_block_an_independent_artist(self):
        data = report("M.R.", "genre detail")
        group = direct("group", "M.R.", 1, "indirect", parent="Jazz recordings")
        detail = direct("genre", "Jazz recordings", 2, "indirect")
        artist, = select(data, group, detail)["questions"]
        self.assertEqual(artist["question"], "Do you like M.R.?")
        self.assertFalse(artist["parents"])
