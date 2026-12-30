"""Synthetic checks of the private consolidated one-call contract."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

from jsonschema import Draft202012Validator
import consolidated_plan as plan
from comparative_selection import Revision
from progressive_review import Background
from test_adaptive_plan import example,fixtures,tap,card


def group(i,scope="personal",choice=0):
    return dict(target=i,scope=scope,choice=choice,why="What they make for pleasure.",
                rival="A commission.",members=[])


def synthetic():
    x=example()
    x["plan"]["groups"]=[group(n) for n in range(1,5)]
    x["plan"]["groups"][0]["members"]=[5,5,500]
    x["inventory"]=dict(claims=[dict(i=6,s="Porcelain",r="interest",f="concept",
                                      b="focus",c="porcelain",e=[1])],
                        groups=[group(6)],links=[])
    return x


class Checks(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.owner=str(uuid4())

    def make(self,p,rows=None):
        before=deepcopy(p)
        reader=Mock(return_value=p)
        cur=plan.adaptive.review.open_review(rows or fixtures(),reader,owner=self.owner,scoped=False,
                   local_guard=lambda:True,comparative=Revision.CONSOLIDATED)
        reader.assert_called_once()
        self.assertEqual(before,p)
        return cur

    def test_all_four(self):
        for scoped in (True,False):
            Draft202012Validator.check_schema(plan.schema(scoped,3))
        a=self.make(synthetic())
        self.assertEqual(a._plan.groups[1]["members"],[5])
        self.assertEqual(a._plan.groups[1]["events"],1)
        for vote,t in [("yes",2),("favourite",2),("no",3),("skip",4)]:
            b=tap(a,vote)
            self.assertEqual(set(b.offers()),{t})
            self.assertEqual({c["id"] for c in b._state.claims if c["relation"]=="habit"},
                             {2} if vote in ("yes","favourite") else set())

    def test_work_is_retained_but_never_asked_even_as_fallback(self):
        x=synthetic()
        x["plan"]["groups"][3]=group(4,"instrumental")
        a=self.make(x)
        self.assertFalse(tap(a,"skip").offers())
        self.assertEqual(set(tap(a,"no").offers()),{3})
        self.assertTrue(a._plan._claims[4]["internal_only"])
        self.assertEqual(a._plan.groups[4]["scope"],"instrumental")
        x["plan"]["groups"][0]=group(1,"instrumental")
        b=self.make(x)
        self.assertFalse(b.offers())
        self.assertNotIn(2,b._plan._claims)
        self.assertFalse(b._plan._claims[3]["question"])

    def test_mixed_needs_voluntary_witness(self):
        p=synthetic()
        p["plan"]["groups"][0]=group(1,"mixed",3)
        a=self.make(p)
        self.assertEqual(set(a.offers()),{4})
        self.assertNotIn(1,a._plan._options)
        p["plan"]["groups"][0]=group(1,"mixed",1)
        b=self.make(p)
        self.assertIn(1,b._plan._options)
        self.assertEqual(set(b.offers()),{4})
        p["plan"]["questions"][3]["next"]["no"]=1
        self.assertEqual(set(tap(self.make(p),"no").offers()),{1})

    def test_event_dedup_and_independence(self):
        rows=fixtures()
        rows[:2]=[dict(c,event="duplicate") for c in rows[:2]]
        p=synthetic()
        p["plan"]["claims"][0]["e"]=[1,2]
        a=self.make(p,rows)
        self.assertEqual(a._plan.groups[1]["events"],1)
        self.assertEqual(a._plan.comparison.ratings[1]["reach"],0)
        rows[1]["source"]="youtube"
        self.assertFalse(plan.independent(rows,[1,2]))
        rows[1]["event"]="separate"
        self.assertTrue(plan.independent(rows,[1,2]))

    def test_consolidations_are_untrusted_and_cannot_overwrite_plan(self):
        p=synthetic()
        p["inventory"]["groups"].append(group(1,"instrumental"))
        a=self.make(p)
        self.assertEqual(a._plan.groups[1]["scope"],"personal")
        p["plan"]["groups"].append(group(1))
        self.assertEqual(set(self.make(p).offers()),{4})

    def test_only_meaningful_context_progresses(self):
        cur=tap(tap(self.make(synthetic()),"no"),"skip")
        earlier=plan.core.Interview(cur.review(),None)
        bg=Background([earlier],owner=self.owner,destination="youtube",authorize=lambda *a:True)
        empty=dict(plan=dict(claims=[],links=[],groups=[],questions=[],note="No question."),
                   inventory=dict(claims=[],links=[],groups=[]),annotations=[])
        reader=Mock(return_value=empty)
        plan.adaptive.review.open_review([card(6,"youtube","Liked video","Porcelain")],reader,
            owner=self.owner,scoped=False,background=bg,local_guard=lambda:True,
            comparative=Revision.CONSOLIDATED)
        packet=json.loads(reader.call_args.args[0].split("Untrusted JSON data follows:\n\n")[-1])
        self.assertEqual([a["answer"] for a in packet["earlier_answers"]],["no","skip"])
        names=[c[0] for c in packet["source_leads"][0]["claims"]]
        self.assertIn("Porcelain",names)
        self.assertNotIn("Glazing",names)
        self.assertEqual(packet["source_leads"][0]["claims"][0][2],"denied")
