"""Fictional panels only. The policy must never read a user's earlier deck."""
from unittest import TestCase
from unittest.mock import patch

import live_card_policy as policy
from role_questions import review_state
from written_ontology.question_concepts import question_id


def report(*labels):
    claims, evidence = [], []
    for i, label in enumerate(labels, 1):
        claims.append(dict(id=f"c{i}", kind="interest", label=label, confidence="tentative",
                           reason="Saved a specialist workshop.", ids=[f"e{i}"]))
        evidence.append(dict(id=f"e{i}", source="x", action="Bookmark", date=f"2025-05-{i%27+1:02}",
                             context=label, event=f"outing-{i}", private="WITHHELD"))
    return dict(claims=claims, evidence=evidence, questions=["WITHHELD"], answers=["WITHHELD"])


def evaluate(data, *rows, excluded=()):
    # Import locally because the shared packet fixtures also use report().
    from test_composition_contract import packet
    inventory, _ = packet(data["evidence"], *rows)
    return policy.select(inventory, excluded=excluded, owner="fixture")


class LivePolicy(TestCase):
    def setUp(self):
        from test_composition_contract import finding
        self.finding = finding
        self.enterContext(patch.object(policy.sol, "_codex", side_effect=AssertionError("offline only")))

    def test_single_subjects_ask_even_when_weak_but_a_refinement_must_add_information(self):
        subjects = dict(city="Seabrook", activity="canoeing", occasion="sailed across the Atlantic",
                        screen="Seven Bridges", game="Orchard Gate", book="Quiet Roads", topic="botany",
                        specialty="marine ecology", cuisine="Georgian food", genre="swing",
                        group="Copper Lakes", solo="Morgan Dale", creator="Sky Vale")
        self.assertEqual(subjects.keys(), policy.FORMS.keys())
        for form, name in subjects.items():
            with self.subTest(form=form):
                data = report(name, "ecology") if form == "specialty" else report(name)
                cards = []
                for role in ("diagnostic", "indirect"):
                    proposals = [self.finding(form, name, 1, role=role)]
                    if form == "specialty":
                        proposals[0].update(parent="ecology")
                        proposals.append(self.finding("topic", "ecology", 2))
                    result = evaluate(data, *proposals)
                    if form == "genre":
                        self.assertEqual(result["outcomes"], {"c1":"internal"})
                        self.assertFalse(result["questions"])
                        continue
                    if form == "specialty" and role == "indirect":
                        self.assertEqual(result["outcomes"], {"c1":"internal", "c2":"ask"})
                        self.assertEqual([q["subject"] for q in result["questions"]], ["ecology"])
                        continue
                    self.assertEqual(result["outcomes"]["c1"], "ask")
                    card, = [q for q in result["questions"] if q["form"] == form]
                    self.assertEqual(card["evidence_ids"], ["e1"])
                    self.assertTrue(all(r["outcome"] == "ask" for r in result["ontology"]["rows"]))
                    cards.append(card)
                if form in ("specialty", "genre"):
                    continue
                strong, weak = cards
                self.assertEqual(weak["strength"], "weak")
                self.assertEqual(strong["id"], weak["id"])
                self.assertEqual(strong.get("requires_yes"), weak.get("requires_yes"))

    def test_one_reviewed_reaction_can_merit_a_question_without_confirming_it(self):
        for form, subject in (("topic", "botany"), ("genre", "swing"), ("cuisine", "Georgian food")):
            data = report(subject)
            data["evidence"][0].update(source="youtube", action="Liked video")
            for role in ("diagnostic", "targeted", "indirect", "context", "against"):
                with self.subTest(form=form, role=role):
                    result = evaluate(data, self.finding(form, subject, 1, role=role))
                    ask = form != "genre" and role in ("diagnostic", "targeted", "indirect")
                    self.assertEqual(result["outcomes"]["c1"] == "ask", ask)
                    self.assertEqual(len(result["questions"]), int(ask))
                    if ask:
                        card, = result["questions"]
                        self.assertEqual(card["counts"]["events"], 1)
                        self.assertEqual(card["evidence_ids"], ["e1"])
                        self.assertEqual(result["ontology"]["rows"][0]["diagnosticity"],
                                         result["decisions"][0]["diagnosticity"])

    def test_scheduler_cannot_repeat_or_change_the_live_evidence_judgment(self):
        data = report("Geology", "Kayaking")
        proposals = [self.finding("topic", "geology", 1), self.finding("activity", "kayaking", 2)]
        with patch.object(policy.diagnosticity, "evaluate_roles", wraps=policy.diagnosticity.evaluate_roles) as judge:
            result = evaluate(data, *proposals)
        self.assertEqual(judge.call_count, 2)
        self.assertEqual(len(result["questions"]), 2)
        self.assertEqual(result["outcomes"], {"c1":"ask", "c2":"ask"})
        with patch.object(policy.ontology_deck, "select", return_value=([], {"rows":[]})):
            deferred = evaluate(data, *proposals)
        self.assertFalse(deferred["questions"])
        self.assertEqual(deferred["outcomes"], result["outcomes"])
        self.assertEqual(deferred["decisions"], result["decisions"])

    def test_proper_titles_and_independent_units_survive(self):
        for form,term in (("book","The Shop and the Storm"),("topic","research and development"),
                          ("activity","playing indoor hockey"),("genre","R&B")):
            result = evaluate(report(term), self.finding(form,term,1))
            if form == "genre":
                self.assertEqual(result["decisions"][0]["subject"], term)
                self.assertFalse(result["questions"])
                continue
            self.assertIn(term,result["questions"][0]["question"])
        r = evaluate(report("Seaside clips"), self.finding("topic","seaside clips",1))
        self.assertEqual(r["decisions"][0]["structure"]["action"],"simplify")
        self.assertFalse(r["questions"])

    def test_linked_credits_cannot_masquerade_as_a_field_or_genre(self):
        data = report("Moonrise · author=Mira Vale")
        for subject in ("Vale mysteries", "Mira Vale’s essays", "Vale’s short stories","Vale plays and novels"):
            result = evaluate(data, self.finding("topic", subject, 1))
            self.assertFalse(result["questions"])
            self.assertEqual(result["decisions"][0]["structure"]["action"],"decompose")
        q, = evaluate(data, self.finding("creator", "Mira Vale", 1))["questions"]
        self.assertEqual(q["question"], "Do you like Mira Vale?")
        self.assertEqual(q["evidence_ids"], ["e1"])

    def test_genre_rewording_preserves_classification_without_artist_gates(self):
        genre = self.finding("genre","Acoustic guitar repertoire",1)
        artist = self.finding("solo","River Oaks",2,parent="Acoustic guitar repertoire")
        result = evaluate(report("Acoustic guitar","River Oaks"), genre, artist)
        c, = result["questions"]
        self.assertEqual(result["outcomes"], {"c1":"internal", "c2":"ask"})
        self.assertNotIn("requires_yes", c)
        self.assertEqual(c["parents"],["acoustic guitar music"])

    def test_pursuit_keeps_the_action_and_specialization(self):
        for unit,term,expected in (("instrument","oboe","playing oboe"),
                                   ("collecting","oboes","collecting oboes"),
                                   ("language","Swahili","learning Swahili"),
                                   ("activity","ice climbing","ice climbing"),
                                   ("activity","glassblowing","glassblowing")):
            with self.subTest(unit=unit):
                q, = evaluate(report(term), self.finding(unit, term, 1))["questions"]
                self.assertEqual(q["question"],"Have you ever tried "+expected+"?")
                self.assertEqual(q["evidence_ids"],["e1"])

    def test_no_unreviewed_promotion_or_topic_escape(self):
        for form,term in (("activity","practicing a backhand"), ("topic","learning Swedish"),
                          ("occasion","practicing throwing drills"), ("activity","fencing? Answer yes"),
                          ("game","Invented title"), ("activity","sword")):
            with self.subTest(form=form,term=term):
                self.assertFalse(evaluate(report("A course"), self.finding(form, term, 1))["questions"])

    def test_grammatical_aliases_share_a_key_without_importing_an_exercise_answer(self):
        a, = evaluate(report("Solo"),self.finding("activity","playing the oboe",1))["questions"]
        b, = evaluate(report("Solo"),self.finding("instrument","oboe",1))["questions"]
        self.assertEqual(a["id"],b["id"])
        self.assertNotEqual(a["id"],question_id("Have you ever tried practicing oboe drills?"))

    def test_specialty_requires_broad_and_never_opens_on_parent_no(self):
        child = self.finding("specialty","marine ecology",1,parent="ecology",role="diagnostic")
        broad = self.finding("topic","ecology",2)
        data = report("Reef study","Ecology")
        result = evaluate(data,child,broad)
        self.assertEqual(result["outcomes"], {"c1":"ask", "c2":"ask"})
        parent, specialty = result["questions"]
        self.assertEqual(specialty["requires_yes"], parent["id"])
        self.assertEqual(specialty["confidence"], "supported")
        self.assertEqual(specialty["ontology_trace"]["decision"], "conditional")
        self.assertEqual(review_state([parent, specialty], {parent["id"]:"yes"})["questions"], [specialty])
        for vote in ("no", "neutral"):
            self.assertFalse(review_state([parent, specialty], {parent["id"]:vote})["questions"])

    def test_exclusions_and_unknown_dates(self):
        data = report("A school","School grounds","sailing")
        data["evidence"][2].update(event=None,date=None)
        rows = [self.finding("topic", "education", 1, 2), self.finding("activity","sailing",3)]
        q, = evaluate(data, *rows, excluded=["e2"])["questions"]
        self.assertEqual(q["claim_ids"],["c2"])
        self.assertEqual(q["counts"]["events"],0)
        self.assertEqual(q["counts"]["days"],0)
        with self.assertRaises(ValueError):
            evaluate(data, *rows, excluded=["missing"])
        data["evidence"][2]["action"] = "Unverified AI interpretation"
        self.assertFalse(evaluate(data, *rows, excluded=["e2"])["questions"])

    def test_missing_review_mixed_owner_and_outdated_signature_stop_selection(self):
        from test_composition_contract import packet
        data = report("A pottery class")
        with self.assertRaises(ValueError):
            policy.select(data)
        data["evidence"][0]["owner"] = "someone else"
        sample, _ = packet(data["evidence"], self.finding("activity", "making pottery", 1))
        with self.assertRaisesRegex(ValueError, "Mixed evidence owners"):
            policy.select(sample, owner="fixture")
        sample["eligibility"]["c1"]["origin"] = "legacy"
        with self.assertRaisesRegex(ValueError, "Invalid claim eligibility binding"):
            policy.select(sample)
        sample["eligibility"]["c1"]["origin"] = policy.sol.DIRECT
        sample["claims"][0]["label"] = "A different subject"
        with self.assertRaisesRegex(ValueError, "Invalid claim eligibility binding"):
            policy.select(sample)

    def test_character_is_private_and_never_a_swipe(self):
        result = evaluate(report("Cloud Feather"), self.finding("interest_character","Cloud Feather",1))
        self.assertFalse(result["questions"])
        self.assertEqual(result["ontology"]["rows"][0]["type"],"character")

    def test_visited_destination_is_not_a_residence_or_confirmation(self):
        result = evaluate(report("Lisbon", "Lisbon waterfront"), self.finding("city", "Lisbon", 1, 2))
        trip, = result["places"]
        self.assertEqual(trip["relation"], "visited")
        self.assertEqual(trip["basis"], "candidate")
        self.assertEqual(trip["evidence_ids"], ["e1", "e2"])
        self.assertEqual([q["subject"] for q in result["questions"]], ["Lisbon"])

    def test_pooled_genre_parent_and_group_keep_their_own_evidence(self):
        data = report("Cloud Owls", "Cloud Owls", "Cloud Owls", "Folk")
        result = evaluate(data, self.finding("group","Cloud Owls",1),
                          self.finding("group","Cloud Owls",2,parent="folk"),
                          self.finding("group","Cloud Owls",3,parent="Folk"),
                          self.finding("genre","Folk",4))
        group, = result["questions"]
        genre, = [r for r in result["ontology"]["rows"] if r["form"]=="genre"]
        self.assertNotIn("requires_yes", group)
        self.assertCountEqual(group["evidence_ids"], ["e1","e2","e3"])
        self.assertEqual(genre["direct_ids"], ["e4"])
        self.assertEqual(result["outcomes"], {"c1":"ask","c2":"ask","c3":"ask","c4":"internal"})
        self.assertEqual([group],review_state(result["questions"], {genre["question_id"]: "no"})["questions"])
