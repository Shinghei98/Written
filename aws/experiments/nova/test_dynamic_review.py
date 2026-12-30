"""Synthetic private interview tests. No network, account or release changes."""
from itertools import product
import json
from threading import Event
from time import time
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import anchor_reader
import connected_deck as deck
import dynamic_review as review
import sol_anchors as core
from sol_grant import PRIVATE, FITNESS, SolGrant
from test_sol_anchors import card, claim, ask, plan, turn
from test_anchor_observations import OWNER, snapshot, day, pin, workout


def grant(source, data, *, city=False, terms=False, route="api"):
    return SolGrant(owner=OWNER, grant_id=uuid4().hex, transport=route, region="US",
                    retention_seconds=300, purpose=FITNESS if source=="health" else PRIVATE,
                    source=source, revision=deck.revision(source, OWNER, data),
                    fields=deck.fields_for(source, calendar_terms=terms, city=city),
                    current=lambda _:True, released=lambda _:True, expires_at=time()+900)


def location(city="Nairobi"):
    return snapshot("location", [pin(city=city, district="Private road")])


def calendar(topic="linocut"):
    return [card(1, "google_calendar", "Scheduled entry", topic)]


def proposal(question, detail, *, n=1, row=1, kind="consolidation", testimony=()):
    c = claim(n, subject="topic " + str(n), question=question, relation="context",
              form="concept", support=[row], testimony=list(testimony))
    a = dict(ask(n), witness=row, detail=detail, kind=kind)
    result = plan(c) if n==1 else turn(c)
    result["anchors"] = [a]
    return result


def data_from(prompt):
    return json.loads(prompt.split("Untrusted JSON data follows:\n\n")[-1])


class Dynamic(TestCase):
    def setUp(self):
        self.call = self.enterContext(patch.object(anchor_reader,"call"))
        self.valid = Event()
        self.valid.set()
        self.call.return_value=(dict(claims=[],anchors=[],note="No usable distinction."), {})

    def open(self, source, data, **kw):
        kw.setdefault("grant",grant(source, data, city=kw.get("approved_city") is not None,
                                     terms=kw.get("calendar_terms", False)))
        return deck.ConnectedDeck(source, owner=OWNER, authorize=self.valid.is_set, **kw)

    def test_no_implicit_transfer_or_template(self):
        for source, data in (("location", location()), ("google_calendar",calendar()),
                             ("health",snapshot("health",[day("2024-01-01",steps=560)]))):
            for g in (None, grant(source, data,route="cli"), grant(source,{})):
                with self.open(source,data,grant=g) as d:
                    self.assertIsNone(d.prepare(data))
                    self.assertEqual(d.state,"withheld")
        self.call.assert_not_called()

    def test_no_fake_completion_when_key_missing(self):
        self.call.side_effect=anchor_reader.ReaderError("missing-profile-key")
        with self.open("location", location()) as d:
            self.assertIsNone(d.prepare(location()))
            self.assertEqual(d.state,"unavailable")
            self.assertIsNone(d.current())

    def test_verified_no_evidence_vs_abstention(self):
        with self.open("google_calendar",[]) as d:
            self.assertIsNone(d.prepare([]))
            self.assertEqual(d.state,"no_evidence")
        self.call.assert_not_called()
        with self.open("google_calendar",calendar()) as d:
            self.assertIsNone(d.prepare(calendar()))
            self.assertEqual(d.state,"empty")
        self.assertEqual(self.call.call_count,1)

    def test_calendar_fields_and_no_raw_metadata(self):
        for include in (False,True):
            with self.open("google_calendar",calendar(),calendar_terms=include) as d:
                d.prepare(calendar())
                self.assertEqual(d.state,"empty")
                args,kw=self.call.call_args
                p=data_from(args[0])
                self.assertEqual("linocut" in str(p),include)
                self.assertEqual(kw["model"],core.SOL)
                self.assertEqual(kw["transport"],"api")
                self.assertNotIn("local-private",str(p))
                self.assertNotIn(OWNER,str(p))
        self.call.reset_mock()
        bad=[dict(calendar()[0],title="somewhere")]
        with self.open("google_calendar",bad) as d:
            self.assertIsNone(d.prepare(bad))
            self.assertEqual(d.state,"failed")
        self.call.assert_not_called()

    def test_location_permitted_fields(self):
        for city in (None,"Nairobi"):
            with self.open("location",location(),approved_city=city) as d:
                d.prepare(location())
                self.assertEqual(d.state,"empty")
                records=data_from(self.call.call_args.args[0])["records"]
                self.assertEqual("Nairobi" in str(records),city is not None)
                self.assertNotIn("Private road",str(records))
        self.call.reset_mock()
        with self.open("location",location(),approved_city="Kigali") as d:
            self.assertIsNone(d.prepare(location()))
        with self.open("location",location(),approved_city="Nairobi",
                       grant=grant("location",location())) as d:
            self.assertIsNone(d.prepare(location()))
            self.assertEqual(d.state,"withheld")
        self.call.assert_not_called()

    def test_fitness_separate_from_portrait(self):
        data=snapshot("health",[workout("a","2024-01-02T07:03:00Z",30,activity_type="swimming")])
        with self.open("health",data) as d:
            d.prepare(data)
            self.assertEqual(d.state,"empty")
            packet=data_from(self.call.call_args.args[0])
            self.assertIn("Swimming",str(packet))
            self.assertNotIn("2024",str(packet))
            self.assertNotIn("matchmak",self.call.call_args.args[0].lower())
            result=d.handoff()
            self.assertEqual(deck.partition_handoffs([result]).source_only,(result,))
            with self.assertRaises(ValueError):
                core.after_personality([result],[],self.call)
        self.assertEqual(self.call.call_count,1)

    def test_revocation_during_call_cannot_publish(self):
        def revoke(*args,**kwargs):
            self.valid.clear()
            return self.call.return_value
        self.call.side_effect=revoke
        with self.open("location",location()) as d:
            self.assertIsNone(d.prepare(location()))
            self.assertEqual(d.state,"revoked")
        self.call.assert_called_once()

    def test_timing_guard_rechecks_after_reservation(self):
        def reserve(**kw):
            self.valid.clear()
            return True
        def read(*args,**kw):
            self.assertFalse(kw["reserve"](model=core.SOL))
            return self.call.return_value
        self.call.side_effect=read
        with self.open("location",location(),reserve=reserve) as d:
            self.assertIsNone(d.prepare(location()))
            self.assertEqual(d.state,"revoked")
        self.call.assert_called_once()

    def test_all_prepared_paths_use_real_branch_history(self):
        def model(p,sc,**kw):
            t=data_from(p)["testimony"]
            if not t:
                return proposal("Did you attend the linocut class?","linocut"),{}
            if len(t)==1 and core._yes(t[0]):
                return proposal("Did you try linocut at home?","linocut",n=2,
                                kind="extension",testimony=[1]),{}
            return turn(),{}
        self.call.side_effect=model
        for a,b in product(core.CHOICES, repeat=2):
            self.call.reset_mock()
            with self.open("google_calendar",calendar(),calendar_terms=True) as d:
                result=d.prepare(calendar())
                self.assertEqual(d.state,"prepared")
                self.assertEqual(self.call.call_count,13)
                before=self.call.call_count
                first=d.install(result)
                q=d.swipe(first.token,a)
                if a in ("yes","favourite"):
                    self.assertIn("home",q.question)
                    self.assertIsNone(d.swipe(q.token,b))
                else:
                    self.assertIsNone(q)
                self.assertEqual(self.call.call_count,before)
                self.assertEqual(len(d.handoff().review().history), 2 if q else 1)

    def test_shared_premise_can_close_deck_without_confirming_dependent_claims(self):
        data=[card(i,"outlook_calendar","Scheduled entry","Repair fair "+item)
              for i,item in enumerate(("briefing","workbench","cleanup"),1)]
        proposed=[claim(i,subject=subject,form="concept",relation="context",question=q,support=s)
                  for i,(subject,q,s) in enumerate((
                      ("Repair fair","Did you attend the repair fair?",[1,2,3]),
                      ("Workbench","Did you use the workbench?",[2]),
                      ("Cleanup","Did you stay for cleanup?",[3])),1)]
        def model(p,sc,**kw):
            votes=data_from(p)["testimony"]
            if not votes:
                initial=plan(*proposed)
                initial["anchors"]=[dict(ask(1,[2,3]),witness=1,detail="repair fair")]
                return initial,{}
            vote,=votes
            result=turn()
            if vote["answer"]!="skip":
                change="strengthened" if core._yes(vote) else "suspended"
                result["changes"]=[dict(claim=i,effect=change,why="Same event.") for i in (2,3)]
            return result,{}
        self.call.side_effect=model
        for choice,direct,linked in (("yes","confirmed","strengthened"),
                                     ("favourite","confirmed favourite","strengthened"),
                                     ("no","denied","suspended"),("skip",None,None)):
            self.call.reset_mock()
            with self.open("outlook_calendar",data,calendar_terms=True) as d:
                opening=d.install(d.prepare(data))
                self.assertEqual(self.call.call_count,5)
                self.assertIsNone(d.swipe(opening.token,choice))
                result=d.handoff().review()
                self.assertEqual(result.status,{1:direct,2:linked,3:linked} if direct else {})
                self.assertEqual(len(result.history),1)
                self.assertEqual(self.call.call_count,5)

    def test_ordinary_import_needs_new_observation_when_input_changes(self):
        def read(p,sc):
            if data_from(p)["testimony"]:
                return turn()
            return proposal("Did you bring the canoe on a trip?","canoe")
        for obj,expected in (("canoe","prepared"),("camp stove","failed")):
            with deck.ConnectedDeck("amazon", read, authorize=self.valid.is_set) as d:
                d.prepare([card(context=obj)])
                self.assertEqual(d.state,expected)

    def test_no_confidence_from_a_keyword_in_the_explanation(self):
        for detail in ("city","unknown","Nairobi"):
            fake=proposal("Was this personally meaningful to you?",detail)
            fake["anchors"][0]["why"]="City Nairobi, origin unknown."
            self.call.return_value=(fake,{})
            with self.open("location",location(),approved_city="Nairobi") as d:
                self.assertIsNone(d.prepare(location()))
                self.assertEqual(d.state,"failed")

    def test_question_must_use_specific_approved_city(self):
        for city in ("Natal","Puebla"):
            data=location(city)
            self.call.side_effect=lambda p,sc,**kw: (
                turn() if data_from(p)["testimony"] else
                proposal("Is Natal your current base?", "Natal"), {})
            with self.open("location",data,approved_city=city) as d:
                d.prepare(data)
                self.assertEqual(d.state,"prepared" if city=="Natal" else "failed")

    def test_no_cross_row_extension_from_disowned_premise(self):
        history=[dict(id=1,support=[1],answer="yes",question="Did you use a map?"),
                 dict(id=2,support=[2],answer="no",question="Did you buy a compass?")]
        s=core._State([card(context="map"),card(2,context="compass")],[],[],history,[],{},[],"",False,3)
        for votes in ([],[1],[2]):
            with self.assertRaises(ValueError):
                review._ground(s,proposal("Did you bring a compass?", "compass",n=3,
                                          row=2,kind="extension",testimony=votes),True)

    def test_numeric_boundaries_preserve_logged_quantities(self):
        for detail in ("900","2","2.900","90","2,90"):
            self.assertFalse(review._contains("2,900 steps", detail))
        self.assertTrue(review._contains("2,900 steps", "2,900"))

    def test_spoken_hour_time_group_and_plural_have_real_witnesses(self):
        clock=card(source="health",context="Clock totals 11h=0 12h=15 15h=8")
        review._specific(clock,"Did you walk around 3 p.m.?","3 PM")
        with self.assertRaises(ValueError):
            review._specific(clock,"Did you walk around 11 a.m.?","11 AM")
        day=card(source="health",context="Mon-Fri median=415 steps. Sat-Sun median=320 steps")
        q="Did you walk more on weekdays than on weekends?"
        review._specific(day,q,"Mon-Fri")
        with self.assertRaises(ValueError):
            review._specific(dict(day,context="Mon-Fri median=415 steps"),q,"Mon-Fri")
        for other in ("the weekend","Sat-Sun","weekends"):
            with self.assertRaises(ValueError):
                review._specific(dict(day,context="Mon-Fri median=415 steps"),
                                 f"Did you walk more on weekdays than on {other}?","Mon-Fri")
        review._specific(card(context="Trail map and guidebook"),"Do you collect guidebooks?","guidebook")
        with self.assertRaises(ValueError):
            review._specific(card(context="Trail map"),"Are you interested in trailers?","trail")

    def test_two_clue_topic_requires_distinct_subject_evidence(self):
        rows=[card(context="Warp thread"),card(2,context="Shuttle loom")]
        s=core._State(rows,[],[],[],[],{},[],"",False,3)
        c=claim(subject="Weaving",question="Have you tried weaving?",support=[1,2])
        detail=dict(topic="weaving",first="warp",second_witness=2,second="loom")
        review._shared_subject(s,c,1,detail)
        with self.assertRaises(ValueError):
            review._shared_subject(s,c,1,dict(detail,second="thread"))
        rows[1].update(context=rows[0]["context"])
        with self.assertRaises(ValueError):
            review._shared_subject(s,c,1,dict(detail,second="thread"))

    def test_unspaced_excerpts_keep_literal_provenance_and_other_word_boundaries(self):
        for full, part in (("江南陶瓷工坊","陶瓷"),("染めもの体験","めもの"),
                           ("映像カメラ入門","カメラ"),("陶瓷初級教程","陶瓷"),
                           ("新しいコーヒー器具","コーヒー")):
            self.assertTrue(review._excerpt(full,part))
        for full, part in (("江南陶瓷工坊","陶器"), ("江南陶瓷工坊","瓷"),
                           ("newscasts","news"), ("歌集A陶瓷","陶瓷"),("2,900 steps","900 steps"),
                           ("編號四三二一","三二"), ("山川abc", "川a"),
                           ("總共五十二公里","二公里"),("第十八題","第十"),
                           ("コーヒー", "ーー")):
            self.assertFalse(review._excerpt(full,part))
        rows=[card(context="Ceramic workshop"),card(2,context="江南陶瓷工坊")]
        s=core._State(rows,[],[],[],[],{},[],"",False,3)
        c=claim(subject="Glazing",question="Have you tried glazing?",support=[1,2])
        detail=dict(topic="glazing",first="ceramic",second_witness=2,second="陶瓷")
        review._shared_subject(s,c,1,detail)
        rows[1]["event"]=rows[0]["event"]
        with self.assertRaises(ValueError):
            review._shared_subject(s,c,1,detail)

    def test_one_measurement_cannot_license_another(self):
        row=card(source="health",context="Recorded total=2,900 steps. Missing days=3.")
        review._specific(row,"Did the 2,900 steps come from a single walk?","2,900 steps")
        for unsupported in ("852 steps", "3 steps", "2,900 minutes", "5h"):
            with self.assertRaises(ValueError):
                review._specific(row,f"Were {unsupported} part of your 2,900 steps?","2,900 steps")
        duration=card(source="health",context="Recorded workout. Distinct logs=1. Total=25 minutes.")
        review._specific(duration,"Were the 25 minutes your workout?","25 minutes")

    def test_existing_related_claim_requires_current_support_and_matching_affirmative(self):
        q=proposal("Did you use the kiln?", "kiln", n=3, kind="extension")
        c=q["new_claims"].pop()
        history=[dict(id=1,support=[1],answer="yes",question="Did you rent a kiln?"),
                 dict(id=2,support=[2],answer="skip",question="Did you buy clay?")]
        s=core._State([card(context="kiln"),card(2,context="clay")],[c],[],history,[],
                      {3:"strengthened"},[],"",False,3)
        from copy import deepcopy
        review._ground(s,deepcopy(q),True)
        for invalid in (dict(support=[2]),dict(answer="no"),dict(answer="skip")):
            other=deepcopy(s)
            other.history[0].update(invalid)
            with self.assertRaises(ValueError):
                review._ground(other,deepcopy(q),True)
        q["changes"]=turn(updates=[3])["changes"]
        with self.assertRaises(ValueError):
            review._ground(s,q,True)

    def test_skip_never_votes_but_later_evidence_can_change_support(self):
        first=claim(1,"Ceramics workshop",relation="context",question="Did you join the workshop?")
        second=claim(2,"Studio",relation="context",question="Did you use the studio?")
        st=core._State([card(context="Workshop and studio")],[first,second],[ask(1)],[],[],
                       {},[],"",False,3,grounded=True)
        skipped=core._record(st,1,"skip")
        follow=core._assess(skipped,turn(queue=[2],updates=[1]),turn=True)
        self.assertEqual(follow.status,{})
        answered=core._record(follow,2,"no")
        changed=core._assess(answered,turn(queue=[1],updates=[1]),turn=True)
        self.assertEqual(changed.status,{1:"weakened",2:"denied"})
        self.assertFalse(changed.queue)
        self.assertEqual([a["answer"]for a in changed.history],["skip","no"])
