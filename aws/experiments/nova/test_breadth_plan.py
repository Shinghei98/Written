"""Synthetic, offline checks for the independent compact inventory."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from jsonschema import Draft202012Validator

import breadth_plan as policy
from comparative_selection import Revision
from test_adaptive_plan import fixtures, tap, card
from test_consolidated_plan import synthetic


def item(i, v, r="interest", e=(1,)):
    return dict(i=i, e=list(e), v=v, r=r)


def empty():
    return dict(plan=dict(claims=[],links=[],groups=[],questions=[],note="No check."),
                inventory=dict(claims=[],links=[],groups=[]),annotations=[])


def recorded(i=1, title="Far Orbit", **fields):
    return dict(card(i, source="apple_music", action="Explicit like", context=title),
                music=dict(title=title, **fields))


class Breadth(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.owner=str(uuid4())

    def open(self, raw, rows=None):
        before=deepcopy(raw)
        self.reader=Mock(return_value=raw)
        cur=policy.prior.adaptive.review.open_review(rows or fixtures(),self.reader,
            owner=self.owner,scoped=False,local_guard=lambda:True,comparative=Revision.BREADTH)
        self.assertEqual(before, raw)
        self.reader.assert_called_once()
        return cur

    def test_restores_separate_discovery_and_unchanged_contract_for_graph(self):
        for scope in (True, False):
            spec=policy.schema(scope,3)
            Draft202012Validator.check_schema(spec)
            self.assertEqual(spec["properties"]["plan"],
                             policy.prior.schema(scope,3)["properties"]["plan"])
            claims=spec["properties"]["inventory"]["properties"]["claims"]
            self.assertNotIn("maxItems",claims)
            probe=empty()
            probe["inventory"]["claims"]=[item(1,"concept focus|A")]
            self.assertEqual(Draft202012Validator(spec).is_valid(probe),not scope)
        self.open(empty())
        prompt,_=self.reader.call_args.args
        self.assertTrue(prompt.startswith("written-breadth-1\n"))
        self.assertIn("EACH credible specific subject",prompt)
        self.assertIn("form basis|subject|cue",prompt)
        packet=json.loads(prompt.split("Untrusted JSON data follows:\n\n",1)[1])
        self.assertEqual(len(packet["records"]["evidence"]),len(fixtures()))

    def test_interest_can_coexist_with_consumption_and_broader_claims(self):
        raw=empty()
        raw["inventory"]["claims"]=[
            item(1,"work focus|@artist/title","preference"),
            item(2,"work episode|@artist/title|@title","experience"),
            item(3,"person focus|@composer"),
            item(4,"concept focus|@genre"),
            item(5,"work focus|@album")]
        raw["inventory"]["groups"]=[dict(target=4,scope="personal",choice=0,members=[1,3],
            why="A genre spans different recordings.",rival="A single collection.")]
        rows=[recorded(artist="Lumen",composer="Kai Finch",genre="Chamber folk",album="Night Winds")]
        cur=self.open(raw,rows)
        self.assertFalse(cur.offers())
        self.assertEqual(len(cur.review().claims),5)
        self.assertEqual(cur._plan.groups[4]["events"],1)
        self.assertEqual(cur._plan.groups[4]["members"],[1,3])
        self.assertEqual(cur._plan._claims[1]["subject"],"Lumen’s Far Orbit")
        self.assertEqual(cur.review().status.get(1,"unresolved"),"unresolved")

    def test_exact_credited_work_needs_the_complete_contributor_on_the_same_record(self):
        rows=[recorded(artist="Lumen"),recorded(2,"Green Cove",artist="Fern")]
        raw=empty()
        raw["inventory"]["claims"]=[
            item(1,"work focus|Lumen's Far Orbit"),
            item(2,"work focus|Lumen's Green Cove",e=[1,2]),
            item(3,"work focus|Lumen's Orbit"),
            item(4,"work focus|@composer/title"),
            item(5,"person focus|@artist/title"),
            item(6,"work focus|@artist/title",e=[2])]
        cur=self.open(raw,rows)
        self.assertEqual(set(cur._plan._claims),{1,6})
        self.assertEqual(cur._plan._claims[6]["subject"],"Fern’s Green Cove")
        self.assertEqual(policy.expand(raw,rows)["inventory"]["claims"][0]["c"],"Far Orbit")
        self.assertIn("incomplete",cur._plan.exclusions[4])

    def test_missing_invalid_or_private_fields_are_isolated(self):
        raw=empty()
        raw["inventory"]["claims"]=[item(1,"concept focus|@id"),
            item(2,"activity focus|@context","habit"),
            item(3,"work|Missing basis"), item(4,"concept focus|@context",e=[0]),
            item(5,"object focus|@context",e=[1]),item(6,"activity episode|@action","experience"),
            item(7,"object focus|@context",e=[2]),item(8,"object focus|@context",e=[400])]
        cur=self.open(raw,[card(1),card(2,context="Action only")])
        self.assertEqual(set(cur._plan._claims),{5})
        self.assertEqual(cur._plan._claims[5]["subject"],"Stoneware clay")
        self.assertEqual(len(cur._plan.exclusions),7)
        self.assertNotIn("local-private",str(cur._plan._claims))

    def test_answer_paths_and_status_survive_unasked_tail(self):
        raw=synthetic()
        raw["inventory"]["claims"]=[item(6,"concept focus|Porcelain|porcelain"),
                                    item(7,"object focus|Reference book",e=[4])]
        raw["inventory"]["groups"][0]["members"]=[1,5]
        cur=self.open(raw)
        self.assertEqual(cur._plan.groups[6]["members"],[1,5])
        for answer,dest in zip(policy.core.CHOICES,(2,3,4,2),strict=True):
            nxt=tap(cur,answer)
            self.assertEqual(set(nxt.offers()),{dest})
            self.assertIn(7,[c["id"] for c in nxt.review().claims])
            self.assertNotIn(7,nxt.review().status)
        self.reader.assert_called_once()

    def test_tail_cannot_manufacture_a_question_or_support_an_early_vote(self):
        raw=synthetic()
        raw["inventory"]["claims"]=[item(6,"concept focus|Porcelain")]
        raw["plan"]["questions"][0]["on_yes"][0]["claim"]=6
        with self.assertRaises(ValueError):
            self.open(raw)
        raw=synthetic()
        raw["inventory"]["claims"]=[item(1,"concept focus|Porcelain")]
        with self.assertRaises(ValueError):
            self.open(raw)
