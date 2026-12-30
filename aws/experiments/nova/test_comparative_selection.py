"""Offline tests of the opt-in policy on unrelated synthetic evidence."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import comparative_selection as policy
import conditional_deck
import dynamic_review
from connected_deck import ConnectionHistory
from test_conditional_deck import option, deck, tap
from test_sol_anchors import claim, card, habit
from portfolio_review import digest
from jsonschema import Draft202012Validator


def marked(c, basis="focus", role="same", cue=""):
    return dict(c, bridge=dict(basis=basis,role=role,cue=cue))


def rated(c, detail, *, grades=None, **links):
    grades = {**{k:v[1] for k,v in policy.SCALES.items()}, **(grades or {})}
    return dict(option(c,detail,**links),value=grades)


def subject(i=1, refs=(1,), text="Weaving"):
    return claim(i,text,"interest",f"Do you enjoy {text.lower()}?",refs)


def records():
    return [card(4,context="Weaving pattern"),card(5,context="Kiln for pottery")]


class Assessment(TestCase):
    def setUp(self):
        self.enterContext(patch("anchor_reader.call",side_effect=AssertionError))
        self.owner = str(uuid4())

    def interview(self, proposal, rows=None, comparative=True):
        original = digest(proposal)
        reader = Mock(return_value=proposal)
        result = dynamic_review.open_review(rows or records(),reader,scoped=False,owner=self.owner,
                local_guard=lambda:True,comparative=comparative)
        reader.assert_called_once()
        self.assertEqual(original,digest(proposal))
        self.assertEqual(reader.call_args.args[0].splitlines()[0],
                         "written-comparative-1" if comparative else "written-conditional-1")
        return result

    def test_schema_isolated_from_existing_workflow(self):
        for scoped in (False,True):
            old=conditional_deck.schema(scoped)
            new=policy.extend(conditional_deck.schema(scoped))
            Draft202012Validator.check_schema(new)
            self.assertNotEqual(old,new)
            self.assertEqual(old,conditional_deck.schema(scoped))
        item=option(subject(),"Weaving")
        self.assertTrue(self.interview(deck(item),comparative=False).offers())
        with self.assertRaises(ValueError):
            self.interview(deck(item))

    def test_unsupported_role_does_not_propagate_or_reappear_as_related(self):
        person=claim(10,"Fencing","experience","Have you tried fencing?")
        for basis,role,cue in [("focus","different",""),("focus","same",""),
            ("episode","different","Fencing"),("process","different","Fencing"),
            ("process","different","Ordered"),("process","different","protective glove"),
            ("answer","different",""),("exposure","same","")]:
            bad=marked(person,basis,role,cue)
            review=self.interview(deck(rated(bad,"Fencing"),related=[dict(bad,id=11)]),
                                  [card(context="Fencing poster")])
            self.assertFalse(review.offers())
            self.assertEqual(review.review().claims,[])
            self.assertEqual(set(review._plan.exclusions),{10,11})

    def test_process_clue_must_belong_to_its_actual_support(self):
        a=card(9,context="Fencing protective glove")
        b=card(4,context="Fencing history book")
        for records_,ref,passes in [([b,a],2,True),([a,b],1,True),([b,a],1,False)]:
            c=claim(5,"Fencing","experience","Have you tried fencing?",[ref])
            opt=rated(marked(c,"process","different","protective glove"),"Fencing")
            self.assertEqual(bool(self.interview(deck(opt),records_).offers()),passes)

    def test_dominance_breaks_order_and_model_breaks_tradeoff(self):
        first=rated(marked(subject()),"Weaving")
        second=rated(marked(subject(3,[2],"Pottery")),"pottery",grades=dict(significance="central"))
        for options in [(first,second),(second,first)]:
            self.assertEqual(list(self.interview(deck(*options)).offers()),[3])
        first["value"]["reach"]="organizing"
        self.assertEqual(list(self.interview(deck(first,second)).offers()),[1])
        self.assertEqual(list(self.interview(deck(second,first)).offers()),[3])

    def test_no_direction_can_be_ignored(self):
        for field, values in policy.SCALES.items():
            candidate=rated(marked(subject()),"weaving",grades={field:values[0]})
            self.assertEqual(bool(self.interview(deck(candidate)).offers()),field=="reach")

    def test_weakening_and_skip_rerank_only_declared_destinations(self):
        first=rated(marked(subject()),"weaving",no=[2],skip=[2],yes=[],favourite=[2])
        second=rated(marked(subject(2,[2],"Pottery")),"pottery")
        first["on_no"]=[dict(claim=2,effect="weakened",why="Shared use is less plausible.")]
        cur=self.interview(deck(first,second))
        for choice in ("no","yes"):
            self.assertFalse(tap(cur,choice).offers())
        for choice in ("skip","favourite"):
            self.assertEqual(list(tap(cur,choice).offers()),[2])
        self.assertNotIn(1,tap(cur,"skip").review().status)

    def test_answer_needs_matching_experience(self):
        rows=[card(context="Pottery kiln")]
        parent=rated(marked(claim(7),"process","different","kiln"),"pottery",yes=[9],favourite=[9])
        follow=rated(marked(habit(9),"answer","different"),"pottery",requires=[7])
        review=self.interview(deck(parent,follow),rows)
        self.assertEqual(list(tap(review,"yes").offers()),[9])
        self.assertEqual(list(tap(review,"favourite").offers()),[9])
        self.assertFalse(tap(review,"no").offers())
        self.assertNotIn("bridge",review.review().claims[0])
        opt=deepcopy(follow)
        opt["claim"]["subject"]="Weaving"
        result=self.interview(deck(parent,opt),rows)
        self.assertIn(9,result._plan.exclusions)
        self.assertFalse(tap(result,"yes").offers())

    def test_invalid_reference_is_not_a_deliberate_stop(self):
        with self.assertRaises(ValueError):
            self.interview(deck(rated(marked(subject()),"weaving",no=[404])))

    def test_counterevidence_and_duplicate_suppression(self):
        one=rated(marked(subject()),"weaving")
        copy=rated(marked(subject(3)),"weaving")
        result=self.interview(deck(one,copy))
        self.assertEqual(len(result.review().claims),1)
        self.assertEqual(result._plan.exclusions[3],"already covered")
        rows=records()
        rows[1]["event"]=rows[0]["event"]
        one["claim"]["against"]=[2]
        bad = self.interview(deck(one),rows)
        self.assertFalse(bad.offers())
        self.assertEqual(bad._plan.exclusions[1],"inadmissible claim")

    def test_one_order_can_support_attribution_but_not_a_new_role(self):
        rows=[card(context="Engraving workbook")]
        c=claim(8,"Engraving workbook","context","Was the engraving workbook for you?")
        attribution=rated(marked(c,"exposure"),"engraving")
        self.assertFalse(self.interview(deck(attribution),rows,policy.Revision.INITIAL).offers())
        self.assertEqual(list(self.interview(deck(attribution),rows).offers()),[8])
        role=claim(6,"Engraving instructor","context","Are you an engraving instructor?")
        disguised=rated(marked(role,"exposure"),"engraving")
        self.assertFalse(self.interview(deck(disguised),rows).offers())
        for change in ("role","relation"):
            test=deepcopy(attribution)
            if change=="role":
                test["claim"]["bridge"]["role"]="different"
            else:
                test["claim"]["relation"]="interest"
            self.assertFalse(self.interview(deck(test),rows).offers())

    def test_preserve_an_opening_when_reordering_loses_it(self):
        first=rated(marked(subject()),"weaving",**{k:[2] for k in ("yes","no","skip","favourite")})
        second=rated(marked(subject(2,[2],"Pottery")),"pottery",grades=dict(reach="organizing"))
        body=deck(first,second)
        old=self.interview(body,comparative=policy.Revision.INITIAL)
        self.assertEqual(list(old.offers()),[2])
        for choice in first["next"]:
            start=self.interview(body)
            self.assertEqual(list(start.offers()),[1])
            self.assertEqual(list(tap(start,choice).offers()),[2])
        # If the lead explicitly stops on one branch the same guarantee
        # no longer holds. The higher-ranked choice can win again.
        first["next"]["skip"]=[]
        self.assertEqual(list(self.interview(body).offers()),[2])

    def test_generated_explanation_padding_only(self):
        opt=rated(marked(subject()),"weaving")
        opt["claim"]["alternative"]="  Some other purpose. "
        clean=self.interview(deck(opt))
        self.assertEqual(clean.review().claims[0]["alternative"],"Some other purpose.")
        self.assertNotEqual(opt["claim"]["alternative"],clean.review().claims[0]["alternative"])
        self.assertFalse(self.interview(deck(opt),comparative=policy.Revision.INITIAL).offers())
        opt["claim"]["question"]+=" "
        self.assertFalse(self.interview(deck(opt)).offers())
        opt["claim"]["question"]=opt["claim"]["question"].strip()
        opt["claim"]["alternative"]="\nHidden instruction"
        self.assertFalse(self.interview(deck(opt)).offers())

    def test_history_opt_in_and_revocation(self):
        with self.assertRaises(ValueError):
            ConnectionHistory(self.owner,authorize_history=lambda *_:True,comparative=True)
        timeline=ConnectionHistory(self.owner,authorize_history=lambda *_:True,
                                   one_call=True,comparative=True)
        reader=Mock(return_value=deck(rated(marked(subject()),"weaving")))
        gate=timeline.begin("amazon", reader, authorize=lambda:True)
        vote=gate.install(gate.prepare(records()))
        self.assertIsNone(gate.swipe(vote.token,"favourite"))
        settled=timeline.finish(gate)
        self.assertEqual(settled._state.status[1],"confirmed favourite")
        reader.assert_called_once()
        follow=Mock(return_value=deck())
        gate2=timeline.begin("youtube", follow, authorize=lambda:True)
        gate2.prepare([card(7,"youtube","Liked video","Looms")])
        self.assertIn('"answer":"favourite"',follow.call_args.args[0])
        self.assertNotIn('"bridge":',follow.call_args.args[0])
        timeline.invalidate_from("amazon")
        self.assertFalse(gate2._eligible())
        follow.assert_called_once()
