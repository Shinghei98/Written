"""Synthetic subject reviews. Only the cited selections can justify a narrower term."""
from unittest import TestCase
from unittest.mock import patch

import live_card_policy as policy
from test_live_card_policy import report
from test_direct_pooling import direct, select
from test_composition_contract import bound, finding


def proof(term, base, *qualifiers):
    parts = [dict(text=text, ids=list(ids)) for text, ids in qualifiers]
    return dict(form="topic", subject=term, composition=dict(base=base, qualifiers=parts))


class ParentFirst(TestCase):
    def test_level_feedback_distinguishes_interest_from_question_quality(self):
        from test_direct_pooling import bound
        data = bound(report("Glazing course", "Wheel class"),
                     direct("topic", "ceramics", 1),
                     direct("specialty", "raku", 2, parent="ceramics"))
        def choose(*votes):
            return policy.select(data, owner="fixture", scope_votes=votes)["questions"]
        self.assertEqual(len(choose()), 1)
        self.assertEqual(len(choose(("genre","detail","yes"))), 1)
        self.assertEqual(len(choose(("topic","detail","neutral"))), 1)
        root, follow = choose(("topic","detail","yes"))
        self.assertEqual(follow["requires_yes"], root["id"])
        self.assertEqual(follow["structure"]["scope"]["basis"], "personal_feedback")
        priors = policy.card_learning.scope_priors([
            ("topic","detail","neutral"), ("topic","base","no")])
        self.assertEqual(priors["topic","detail"], dict(interest=.5, non_neutral=.4))
        self.assertEqual(priors["topic","base"], dict(interest=.4, non_neutral=.6))

    def test_same_choices_stay_cited_at_their_own_level(self):
        for form, term, parent in (("genre","desert blues","blues"),
                                   ("cuisine","coastal food","regional food")):
            result = select(report("A saved item"), direct(form,term,1,parent=parent),
                            direct(form,parent,1))
            self.assertEqual([q["subject"] for q in result["questions"]],
                             [] if form == "genre" else [parent])
            self.assertEqual(result["outcomes"], {"c1":"internal","c2":"internal" if form=="genre" else "ask"})
            self.assertEqual(len(result["ontology"]["rows"]), 2)
            self.assertTrue(all(r["direct_ids"]==["e1"] for r in result["ontology"]["rows"]))

    def test_ungated_terms_do_not_need_a_feedback_read(self):
        from test_direct_pooling import bound
        data = bound(report("Rare sound"), direct("genre", "zydeco", 1, "indirect"))
        result = policy.select(data, owner="fixture", scope_votes=lambda:self.fail("unnecessary read"))
        self.assertFalse(result["questions"])
        self.assertEqual(result["decisions"][0]["subject"], "zydeco")

    def test_length_does_not_decide_whether_a_phrase_is_an_established_unit(self):
        assess = policy.composition.assess
        for term in ("weaving", "a long established name with multiple words"):
            d = dict(form="topic", subject=term)
            self.assertEqual(assess(d, [], [], {}).rule, "missing_unit_review")
            self.assertFalse(assess(dict(d,composition="single"), [], [], {}).hold)
            self.assertFalse(assess(d, [], [], {}, verified_unit=True).hold)
            parent = dict(type="concept", term=term, parent="wider subject")
            self.assertTrue(assess(dict(d,composition="single"), [parent], [], {}).hold)

    def test_participation_does_not_prove_interest_in_the_modifier(self):
        result = select(report("Race registration"), direct("activity", "racing drones", 1, "diagnostic"))
        self.assertEqual([q["intent"] for q in result["questions"]], ["activity_experience"])
        self.assertFalse(result["decisions"][0]["follow_up"])

    def test_strong_parent_can_unlock_a_supported_specialty(self):
        data = report("Guide to natural history", "Joined a field research group")
        parent = direct("topic", "biology", 1, "diagnostic")
        child = direct("specialty", "botany", 2, "diagnostic", parent="biology")
        with patch.object(policy, "_eligible", wraps=policy._eligible) as eligible:
            a,b = select(data, child, parent)["questions"]
        self.assertEqual(eligible.call_count, 2)
        self.assertEqual((a["subject"],b["subject"]), ("biology","botany"))
        self.assertEqual(b["requires_yes"],a["id"])
        self.assertEqual((a["evidence_ids"],b["evidence_ids"]), (["e1"],["e2"]))

    def test_one_distinctive_choice_can_support_a_rare_subject(self):
        data = report("Enrolled in a field course on alpine flora")
        result = select(data, direct("topic", "alpine botany", 1, "diagnostic"))
        self.assertEqual(result["outcomes"]["c1"], "ask")
        self.assertEqual(result["questions"][0]["evidence_ids"], ["e1"])

    def test_distinctive_choice_cannot_authorize_an_unexamined_modifier(self):
        row = proof("tropical forest ecology", "ecology", ("forest", ["e1"]))
        decision = policy.composition.assess(row, [], [dict(id="e1",context="Forest ecology")], {"e1":"diagnostic"})
        self.assertEqual(decision.rule, "incomplete_distinction")
        self.assertTrue(decision.hold)

    def test_independent_selections_count_but_two_records_of_one_outing_do_not(self):
        data = report("Alpine flora workshop", "Guided study of alpine wildflowers")
        rows = [direct("topic", "alpine botany", n) for n in (1, 2)]
        for one_outing in (False, True):
            if one_outing:
                data["evidence"][1]["event"] = data["evidence"][0]["event"]
            card, = select(data, *rows)["questions"]
            self.assertEqual(card["counts"]["events"], 1 if one_outing else 2)
            self.assertEqual(card["evidence_ids"], ["e1", "e2"])

    def test_each_qualifier_needs_its_own_support(self):
        records = report("Forest field guide", "Forest ecology lecture", "Tropical habitats")["evidence"]
        row = proof("tropical forest ecology", "ecology",
                    ("tropical", ["e3"]), ("forest", ["e1", "e2"]))
        roles = dict(e1="targeted", e2="targeted", e3="context")
        self.assertTrue(policy.composition.assess(row, [], records, roles).hold)
        roles["e3"] = "diagnostic"
        self.assertFalse(policy.composition.assess(row, [], records, roles).hold)

    def test_unbound_specialty_does_not_invent_parent_or_borrow_other_support(self):
        data = report("Alpine flora workshop", "Joined the botanical society")
        child = direct("specialty", "alpine botany", 1, parent="botany")
        with patch.object(policy, "_diagnose", wraps=policy._diagnose) as judge:
            result = select(data, child)
        self.assertEqual(judge.call_count, 1)
        self.assertFalse(result["questions"])

    def test_independently_reviewed_parent_keeps_only_its_own_citations(self):
        data = report("Alpine flower display", "Botany field manual")
        child = direct("specialty", "alpine botany", 1, "context", parent="botany")
        parent = direct("topic", "botany", 2)
        result = select(data, child, parent)
        question, = result["questions"]
        self.assertEqual(question["subject"], "botany")
        self.assertEqual(question["claim_ids"], ["c2"])
        self.assertEqual(question["evidence_ids"], ["e2"])

    def test_invalid_qualifier_citations_cannot_borrow_from_a_sibling(self):
        records = report("Alpine flower display", "Botany field manual")["evidence"]
        for ids in (["e2"], ["e99"], ["e1", "e1"], [True], ["1"]):
            with self.subTest(ids=ids):
                row = proof("alpine botany", "botany", ("alpine", ids))
                verdict = policy.composition.assess(row, [], records[:1], {"e1": "targeted", "e2":"targeted"})
                self.assertTrue(verdict.hold)
        for ids in ([99], [1, 1], [True], ["1"]):
            _, result = bound(records, finding("specialty", "alpine botany", *ids, parent="botany"),
                              finding("topic", "botany", 2))
            parent, = result["items"]
            self.assertEqual(parent["claim"]["ids"], ["e2"])

    def test_renumbered_panel_keeps_each_distinction_bound_to_its_evidence(self):
        row = proof("tropical forest ecology", "ecology", ("tropical", [1, 2]), ("forest", [3]))
        row["readings"] = [dict(role="targeted", ids=[1, 2, 3])]
        policy.remap_observations(row, {1: 7, 2: 4, 3: 9})
        self.assertEqual(row["readings"][0]["ids"], [7, 4, 9])
        self.assertEqual([part["ids"] for part in row["composition"]["qualifiers"]],
                         [[7, 4], [9]])
