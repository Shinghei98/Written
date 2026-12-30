"""Network-free checks for the versioned, compact branch contract."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from jsonschema import Draft202012Validator
import adaptive_plan as plan
from comparative_selection import Revision,SCALES
from test_conditional_deck import tap
from test_sol_anchors import card
from progressive_review import Background


def fixtures():
    return [card(10,context="Pottery kiln and porcelain glaze"),
            card(20,context="Basket weaving patterns"),
            card(30,context="Marine birds guide"),
            card(40,context="Glazing reference book")]


def example():
    def c(i,s,r,f,e,b="focus",cue=""):
        return dict(i=i,s=s,r=r,f=f,e=e,b=b,c=cue)
    def option(target,group,question,row,excerpt,requires=(),after_no=(),routes=()):
        return dict(target=target,family=group,question=question,witness=row,detail=excerpt,
            why="There is a related purchase.",rival="A gift for someone else.",
            requires=list(requires),after_no=list(after_no),
            kind="extension" if requires else "consolidation",
            value={k:v[1] for k,v in SCALES.items()},on_yes=[],on_no=[],
            next=dict(zip(plan.core.CHOICES,routes or [-1]*4)))
    claims=[c(1,"Making pottery","experience","activity",[1],"new-process","kiln"),
            c(2,"Making pottery","habit","activity",[1],"answer"),
            c(3,"Basket weaving","interest","concept",[2]),
            c(4,"Marine birds","interest","concept",[3]),
            c(5,"Glazing","interest","concept",[4])]
    questions=[
        option(1,1,"Have you tried making pottery?",1,"pottery",routes=[2,3,4,2]),
        option(2,1,"Do you regularly make pottery?",1,"pottery",requires=[1]),
        option(3,2,"Do you enjoy basket weaving?",2,"basket weaving",after_no=[1]),
        option(4,3,"Are you interested in marine birds?",3,"marine birds")]
    for answer,effect in (("on_yes","strengthened"),("on_no","weakened")):
        questions[0][answer]=[dict(claim=5,effect=effect,why="Changes the relevance of the book.")]
    return dict(plan=dict(claims=claims,questions=questions,links=[],note='A } and "quote".'),
                annotations=[dict(i=5,logic="A reference was acquired.",alternative="A school list.")])

class Checks(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.owner=str(uuid4())

    def make(self,data,rows=None):
        before=deepcopy(data)
        reader=Mock(return_value=data)
        cur=plan.review.open_review(rows or fixtures(),reader,owner=self.owner,scoped=False,
                                       local_guard=lambda:True,comparative=Revision.ADAPTIVE)
        reader.assert_called_once()
        self.assertEqual(before,data)
        return cur

    def test_schemas_and_four_semantic_routes(self):
        for scoped in (False,True):
            Draft202012Validator.check_schema(plan.schema(scoped))
        for a,k,status in [("yes",2,"strengthened"),("no",3,"weakened"),
                           ("skip",4,None),("favourite",2,"strengthened")]:
            with self.subTest(a):
                cur=self.make(example())
                self.assertEqual(set(cur.offers()),{1})
                result=tap(cur,a)
                self.assertEqual(set(result.offers()),{k})
                self.assertEqual(result.review().status.get(5),status)
                self.assertEqual(2 in {c["id"] for c in result.review().claims},k==2)
                self.assertNotIn(3,result.review().status)
                self.assertFalse(tap(result,"skip").offers())

    def test_gate_survives_wrong_routes(self):
        p=example()
        p["plan"]["questions"][0]["next"]=dict(yes=3,no=2,skip=2,favourite=3)
        for a,k in [("yes",2),("no",3),("skip",4),("favourite",2)]:
            self.assertEqual(set(tap(self.make(p),a).offers()),{k})

    def test_bad_parent_does_not_promote_dependent(self):
        p=example()
        p["plan"]["questions"][0]["witness"]=4
        cur=self.make(p)
        self.assertEqual(set(cur.offers()),{4})
        self.assertNotIn(2,{c["id"] for c in cur.review().claims})
        self.assertIn(1,{c["id"] for c in cur.review().claims})
        self.assertIn(3,cur._plan.card_issues)

    def test_committed_rules_are_immutable(self):
        p=example()
        cur=self.make(p)
        p["plan"]["questions"][0]["next"]["yes"]=-1
        p["plan"]["questions"][1]["requires"]=[]
        self.assertEqual(set(tap(cur,"yes").offers()),{2})
        self.assertEqual(set(tap(cur,"no").offers()),{3})

    def test_prefix_requires_whole_deck_and_exact_completion(self):
        for width in (1,37,99999):
            p=example()
            body=json.dumps(p)
            start=body.index(', "annotations"')
            for_approval=[]
            stream=plan.PlanStream(plan.schema(False),for_approval.append)
            for i in range(0,start-1,width):
                stream.feed(body[i:min(i+width,start-1)])
            self.assertFalse(for_approval)
            stream.feed(body[start-1:])
            stream.finish(p)
            self.assertEqual(for_approval,[p["plan"]])
            p["plan"]["questions"].clear()
            with self.assertRaises(ValueError):
                stream.finish(p)

    def test_skip_is_not_previous_testimony(self):
        cur=tap(tap(self.make(example()),"skip"),"skip")
        earlier=plan.core.Interview(cur.review(),None)
        bg=Background([earlier],owner=self.owner,destination="youtube",authorize=lambda *a:True)
        p=example()
        p["plan"]["questions"]=[]
        p["plan"]["claims"]=[dict(p["plan"]["claims"][3],e=[1])]
        p["plan"]["links"]=[dict(i=4,against=[],testimony=[-1])]
        reader=Mock(return_value=p)
        out=plan.review.open_review([card(99,"youtube","Liked video","Marine birds")],reader,
                owner=self.owner,scoped=False,background=bg,local_guard=lambda:True,
                comparative=Revision.ADAPTIVE)
        self.assertFalse(out.review().claims)
        self.assertIn(4,out._plan.exclusions)

    def test_deck_first_inventory_cannot_change_closed_plan(self):
        p=example()
        spec=plan.schema(False,deck_limit=3)
        Draft202012Validator.check_schema(spec)
        p["inventory"]=dict(claims=[],links=[])
        p["inventory"]["claims"]=[dict(p["plan"]["claims"][-1],i=i) for i in range(6,106)]
        self.assertTrue(Draft202012Validator(spec).is_valid(p))
        self.assertEqual(len(plan.expand(p)["claims"]),105)
        bad=deepcopy(p)
        bad["plan"]["claims"].extend(bad["inventory"]["claims"])
        self.assertFalse(Draft202012Validator(spec).is_valid(bad))
        for tamper in ("duplicate","link","effect","target"):
            bad=deepcopy(p)
            if tamper=="duplicate":
                bad["inventory"]["claims"][0]["i"]=1
            elif tamper=="link":
                bad["inventory"]["links"]=[dict(i=1,against=[],testimony=[])]
            elif tamper=="effect":
                bad["plan"]["questions"][0]["on_no"][0]["claim"]=6
            else:
                bad["plan"]["questions"][0]["target"]=6
            with self.assertRaises(ValueError):
                plan.expand(bad)

    def test_duplicate_links_fail_closed(self):
        p=example()
        p["plan"]["links"]=[dict(i=1,against=[],testimony=[])]*2
        self.assertIn(1,self.make(p)._plan.exclusions)

    def test_notes_do_not_change_activation(self):
        p=example()
        original=self.make(p)
        p["annotations"]=[dict(i=1,logic="Other context",alternative="Another theory.")]
        modified=self.make(p)
        self.assertEqual(original.review(),modified.review())
        self.assertEqual(plan.annotated(p)["claims"][0]["logic"],"Other context")

    def test_skip_avoids_related_questions(self):
        p=example()
        p["plan"]["questions"][3]["family"]=1
        self.assertFalse(tap(self.make(p),"skip").offers())

    def test_examples_keep_role_and_negation_guards(self):
        valid=plan.core._valid_question
        c=dict(subject="Making pottery from tutorials",form="activity",relation="experience")
        q="Have you made pottery from a tutorial like Stoneware Studio?"
        self.assertFalse(valid(dict(c,question=q)))
        self.assertTrue(valid(dict(c,question=q),example="Stoneware Studio"))
        for bad in ("Have you ever liked pottery tutorials?",
                    "Have you watched pottery tutorials like Stoneware Studio?",
                    "Have you used pottery tutorials like Stoneware Studio or watched lessons?",
                    "Have you used pottery tutorials like Stoneware Studio but never made pottery?"):
            self.assertFalse(valid(dict(c,question=bad),example="Stoneware Studio"))
        self.assertFalse(valid(dict(c,question=q),example="Wrong title"))
        pair=dict(topic="nature writing",first="Oak",second="River",second_witness=2)
        c=dict(subject="nature writing",form="concept",relation="interest")
        ok="Do you enjoy nature writing, such as Oak or River?"
        self.assertTrue(valid(dict(c,question=ok),example=pair))
        for bad in ("Do you enjoy Oak or River?",
                    "Do you enjoy nature writing or fiction, such as Oak or River?",
                    "Do you enjoy nature writing, such as Oak or travel?",
                    "Do you enjoy nature writing, such as Oak or do you prefer River?"):
            self.assertFalse(valid(dict(c,question=bad),example=pair))

    def test_shared_second_witness_and_grounded_examples(self):
        p=example()
        q=p["plan"]
        q["claims"]=[dict(i=1,s="Nature writing",r="interest",f="concept",
                          e=[1,2],b="focus",c="Oak"),
                     dict(i=2,s="River stories",r="preference",f="concept",
                          e=[3,2],b="focus",c="Estuary")]
        root,child=q["questions"][:2]
        root.update(question="Do you enjoy nature writing, such as Oak or River?",
                    detail=dict(first="Oak",second="River",second_witness=2,topic="Nature writing"),
                    next=dict(yes=2,no=-1,skip=-1,favourite=2),on_yes=[],on_no=[])
        child.update(question="Do you especially like river stories?",witness=3,
                     detail=dict(first="Estuary",second="River",second_witness=2,topic="River stories"))
        q["questions"]=[root,child]
        rows=[card(i,context=txt) for i,txt in enumerate(("Oak","River","Estuary"),1)]
        def open_example():
            return plan.review.open_review(rows,Mock(return_value=p),owner=self.owner,scoped=False,
                local_guard=lambda:True,comparative=Revision.ADAPTIVE_EXAMPLES)
        self.assertEqual(set(tap(open_example(),"yes").offers()),{2})
        self.assertFalse(tap(open_example(),"no").offers())
        rows[1]["context"]="Something else"
        self.assertFalse(open_example().offers())
