"""Source-neutral discovery, internal handoff and four-way isolation."""
import json
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

from jsonschema import Draft202012Validator
import discovery_deck as d
from test_conditional_deck import rows,tap
from test_sol_anchors import card, hint, claim, habit
from test_comparative_selection import rated, marked
from progressive_review import Background, PERSONALITY
from comparative_selection import Revision
from connected_deck import ConnectionHistory


def sample():
    parent=rated(marked(claim(),"process","different","kiln"),"pottery",
                 yes=[2],favourite=[2])
    follow=rated(marked(habit(),"answer","different"),"pottery",requires=[1])
    parent["on_yes"]=[dict(claim=3,effect="strengthened",why="Making lends support.")]
    offers=[parent,follow]
    catalogue=[o.pop("claim") for o in offers]
    for o,c in zip(offers,catalogue):
        o.update(target=c["id"],question=c.pop("question"))
    interest=marked(claim(3,"Ceramics","interest",support=[2]),cue="ceramics")
    del interest["question"]
    catalogue.append(interest)
    return dict(claims=catalogue,options=offers,note="No other question.")


class Tests(TestCase):
    def setUp(self):
        self.owner=str(uuid4())
        self.rows=[card(1,context="Pottery kiln"),card(2,context="Ceramics book")]
        self.enterContext(patch("anchor_reader.call",side_effect=AssertionError))

    def make(self,p,rows=None,scoped=False):
        frozen=deepcopy(p)
        reader=Mock(return_value=p)
        obj=d.review.open_review(rows or self.rows,reader,scoped=scoped,owner=self.owner,
              local_guard=lambda:True,comparative=Revision.DISCOVERY)
        reader.assert_called_once()
        self.assertEqual(frozen,p)
        return obj

    def test_no_question_required_for_claim_or_carry(self):
        p=sample()
        p["options"]=[]
        p["claims"]=p["claims"][2:]
        cur=self.make(p)
        self.assertFalse(cur.offers())
        self.assertEqual(cur.review().claims[0]["question"],"")
        info=Background([cur],owner=self.owner,destination=PERSONALITY,
              personality=[hint()],authorize=lambda *a:True)
        read=Mock(return_value=dict(claims=[],options=[],note="No join."))
        info.combined([hint()],read,one_call=True,comparative=Revision.DISCOVERY)
        packet=json.loads(read.call_args.args[0].split("Untrusted JSON data follows:\n\n")[-1])
        self.assertEqual(packet["source_leads"][0]["explanation"],p["claims"][0]["logic"])
        self.assertEqual(packet["testimony"],[])

    def test_branches_condition_and_change_internal_claim(self):
        for v in d.core.CHOICES:
            cur=self.make(sample())
            self.assertEqual(set(cur.offers()),{1})
            nxt=tap(cur,v)
            self.assertEqual(bool(nxt.offers()),v in ("yes","favourite"))
            self.assertEqual(2 in [c["id"] for c in nxt.review().claims],bool(nxt.offers()))
            self.assertEqual(nxt.review().status.get(3),"strengthened" if nxt.offers() else None)
            self.assertNotIn(3,nxt.offers())

    def test_unselectable_card_does_not_erase_hypothesis(self):
        for mode in ("unknown","weak","repeat","witness","wording"):
            p=sample()
            opt=p["options"][0]
            if mode=="unknown":opt["next"]["skip"].append(904)
            if mode=="weak":opt["value"]["yes"]="none"
            if mode=="repeat":p["options"].append(deepcopy(opt))
            if mode=="witness":opt["witness"]=2
            if mode=="wording":opt["question"]="unusable"
            cur=self.make(p)
            self.assertFalse(cur.offers())
            self.assertEqual({c["id"] for c in cur.review().claims},{1,3})

    def test_uncited_entities_and_withheld_placeholders(self):
        for text,cue in (("Action only","Action only"),("Hiking map","ceramics")):
            p=sample()
            p["claims"][-1]["bridge"]["cue"]=cue
            cur=self.make(p,[self.rows[0],card(2,context=text)])
            self.assertIn(3,cur._plan.exclusions)

    def test_conditional_origin_and_guarded_inventory(self):
        for kind in ("role","against","testimony","empty","invalid"):
            p=sample()
            c=p["claims"][-1]
            if kind=="role":c["bridge"]["role"]="different"
            if kind=="against":c["against"]=c["support"]
            if kind=="testimony":c["testimony"]=[404]
            if kind=="empty":c["support"]=[]
            if kind=="invalid":c["support"]=[91]
            self.assertIn(3,self.make(p)._plan.exclusions)

    def test_unasked_context_cites_observation(self):
        p=sample()
        p["claims"]=p["claims"][2:]
        p["options"]=[]
        c=p["claims"][0]
        c.update(subject="Ceramics book",relation="context",form="object")
        c["bridge"].update(basis="exposure",cue="")
        self.assertEqual(len(self.make(p).review().claims),1)
        c["subject"]="Ceramics teacher"
        self.assertFalse(self.make(p).review().claims)

    def test_scope_schema_and_host(self):
        for scoped in (True,False):
            Draft202012Validator.check_schema(d.schema(scoped))
        with self.assertRaises(ValueError):
            self.make(sample(),scoped=True)
        ConnectionHistory(self.owner,authorize_history=lambda *a:True,
                          one_call=True,comparative=Revision.DISCOVERY)
        with self.assertRaises(ValueError):
            ConnectionHistory(self.owner,authorize_history=lambda *a:True,
                              comparative=Revision.DISCOVERY)

    def test_prior_context_has_exact_scope_after_reindexing(self):
        payload=sample()
        payload["claims"]=payload["claims"][:1]
        payload["options"]=payload["options"][:1]
        claim=payload["claims"][0]
        option=payload["options"][0]
        claim.update(subject="Pottery kiln",relation="context",form="object")
        claim["bridge"].update(basis="exposure",role="same",cue="")
        option.update(question="Was the pottery kiln for you?",on_yes=[],
                      next={v:[] for v in d.core.CHOICES})
        prior=tap(self.make(payload,rows=[*self.rows,card(4,context="Pottery kiln")]),"no")
        bg=Background([prior],owner=self.owner,destination=PERSONALITY,
                      personality=[hint()],authorize=lambda *a:True)
        for row in (1,3):
            claim["support"]=[row]
            option["witness"]=row
            cur=bg.combined([hint()],Mock(return_value=payload),one_call=True,
                            comparative=Revision.DISCOVERY)
            self.assertFalse(cur.offers())
            self.assertEqual(len(cur.review().claims),int(row==3))

    def test_skipped_card_does_not_veto_new_internal_support(self):
        prior=tap(self.make(sample()),"skip")
        bg=Background([prior],owner=self.owner,destination="youtube",authorize=lambda *a:True)
        payload=sample()
        payload["options"]=[]
        payload["claims"]=payload["claims"][:1]
        reader=Mock(return_value=payload)
        cur=d.review.open_review([card(5,"youtube","Liked video","Firing a pottery kiln")],
            reader,owner=self.owner,background=bg,scoped=False,local_guard=lambda:True,
            comparative=Revision.DISCOVERY)
        self.assertFalse(cur.offers())
        self.assertEqual(cur.review().claims[0]["support"],[1])
        self.assertFalse(cur.review().claims[0]["testimony"])

    def test_literal_titles_and_word_boundaries(self):
        for text,part in (("記録集『春風』山道","『春風』山道"),
                          ("週末“木漏れ日”上映","“木漏れ日”"),
                          ('今夜"雨と森"上映','"雨と森"'),
                          ("週末モカ・コーヒー入門","モカ・コーヒー"),
                          ("音楽家公演 前編特集","公演 前編"),
                          ("器楽の「夕べ」第六夜","器楽の「夕べ」")):
            self.assertFalse(d.review._excerpt(text,part))
            self.assertTrue(d.review._phrase_excerpt(text,part))
        for text,part in (("駅前『映画館』","『映画』"),
                          ("講師花・鳥＿id","花・鳥"),
                          ("語学学校 読書","校 読本"),
                          ("ABC花火 夕方","花火 夕方"),
                          ("北口花火 教室data","花火 教室"),
                          ("量が五十二回 楽曲","二回 楽曲"),
                          ("年表演奏 第十八番","演奏 第十"),
                          ("部屋番号2,900","900"),("newscasts","news"),
                          ("花火写真_講座","写真 講座")):
            self.assertFalse(d.review._phrase_excerpt(text,part))

    def test_revision_changes_local_matching_only(self):
        first,second="『春風』山道","山川 早春"
        records=[card(context="記録集"+first),card(2,context="公演"+second+"編")]
        c=marked(claim(8,"Nature poetry","interest","Do you enjoy nature poetry?",
                       [1,2], form="concept"),cue=first)
        o=rated(c,dict(first=first,second=second,second_witness=2,topic="nature poetry"))
        o.pop("claim")
        o.update(target=c["id"],question=c.pop("question"))
        reader=Mock(return_value=dict(claims=[c],options=[o],note=""))
        for rev,passes in [(Revision.DISCOVERY_INITIAL,False),(Revision.DISCOVERY,True)]:
            cur=d.review.open_review(records,reader,scoped=False,owner=self.owner,
                  local_guard=lambda:True,comparative=rev)
            self.assertEqual(bool(cur.offers()),passes)
            self.assertEqual(bool(cur.review().claims),passes)
        self.assertEqual(reader.call_args_list[0],reader.call_args_list[1])

    def test_direct_multilingual_card_has_a_verbatim_clue(self):
        text="記録集『水辺』森川編"
        term="『水辺』森川"
        for basis in ("exposure","episode","process"):
            cue=dict(exposure="",episode=term,process="記録集『水辺』")[basis]
            c=marked(claim(5,term,"context",f"Did you read {term}?",form="work"),
                     basis=basis,cue=cue)
            o=rated(c,term)
            o.pop("claim")
            o.update(target=c["id"],question=c.pop("question"))
            p=dict(claims=[c],options=[o],note="")
            self.assertTrue(self.make(p,[card(context=text)]).offers())
            self.assertFalse(self.make(p,[card(context=text.replace("水","川"))]).offers())
