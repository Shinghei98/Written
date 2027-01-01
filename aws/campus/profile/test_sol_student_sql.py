"""Disposable account-to-Memories rehearsal of the student breadth-v1 SQL route."""
from copy import deepcopy
import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

import test_nova_rehearsal as previous


HERE = Path(__file__).resolve().parent
POLICY = "campus-sol-breadth-us-v1"
ANCHORS = "campus-anchors-sol-us-v1"
PIPELINE = "campus-us-sol-breadth"


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE")=="campus-us-sol61",
            "requires the disposable pre-upgrade US campus fixture")
class StudentBridge(TestCase):
    """Use the existing student roles. Only the provider responses are synthetic."""

    def setUp(self):
        from test_fixture import MIGRATIONS, _part
        from test_sol_publication import accepted, empty
        self.accepted, self.empty = accepted, empty
        self.db = db = previous.NovaUpgrade()
        self.addCleanup(db.doCleanups)
        db.setUp()
        db.install()
        self.sql, self.app = db.sql, db.app
        self.sql(_part(509, "create or replace function api.personality_claim_evidence(",
                       "create or replace function api.edit_personality_claim("))
        self.sql(next(MIGRATIONS.glob("0551_*.sql")).read_text())
        for name in ("anchor_answer_scope","nova_personality_anchors","anchor_context_scope",
                     "sol_student","sol_memory"):
            self.sql((HERE / (name + ".sql")).read_text())
        self.app.pipeline = PIPELINE
        db.warm()
        self.assertEqual(db.join(previous.FULL,96), "unavailable")
        self.assertEqual(db.join(POLICY,97), "unavailable")
        self.assertEqual(db.status(POLICY,98), {"state":"needs_consent"})
        self.assertEqual(db.join(POLICY,98), "active")
        self.assertEqual(db.status(POLICY,98), {"state":"active"})
        self.other = str(uuid4())
        self.sql("""update public.distilled_records
                       set name='Pottery kiln, basket weaving, marine birds and dog photography'
                     where source='amazon' and user_id=$1""",[self.app.owner])

    def worker(self, expr, *args):
        return self.app.role("written_profile_worker","select private."+expr+" as r",*args)[0]["r"]

    def read(self, expr, *args, owner=None):
        return self.app.rpc("select api."+expr+" as r",list(args),owner=owner)["r"]

    def take(self):
        self.sql("update private.campus_profile_pool set next_start=null")
        job = self.db.take()
        self.assertEqual(job["data"]["pipeline"],PIPELINE)
        self.assertEqual(job["data"]["sol_policy"],POLICY)
        self.assertEqual(job["data"]["owner"],self.app.owner)
        return job

    def reserve(self, job):
        bind = "campus_sol_reserve($1,$2)"
        self.assertFalse(self.worker(bind,job["ticket"],4_000_001))
        self.assertTrue(self.worker(bind,job["ticket"],1200))
        self.assertFalse(self.worker(bind,job["ticket"],1200))

    def complete(self, job, value, units=750):
        return self.worker("campus_profile_complete($1,$2)",job["ticket"],
                           json.dumps(dict(value,sol_units=units)))

    def commit(self, wire, path, owner=None):
        reply = self.read("commit_campus_sol_deck($1,$2,$3)",wire["run_id"],
                          wire["revision"],path,owner=owner)
        return reply["state"]

    def profile_request(self, sources=previous.SOURCES):
        return self.app.rpc("select state from api.request_campus_anchor_profile($1,null,$2,$3)",
                            [self.app.batch,sources,ANCHORS])["state"]

    def pending(self, owner=None):
        return self.app.rpc("select coalesce(jsonb_agg(p),'[]') as items from api.campus_sol_pending() p",
                            [],owner=owner)["items"]

    def source(self, *, while_running=None, references=False):
        import sol_evidence, sol_student
        start = self.read("request_campus_anchors($1,$2)", "amazon", ANCHORS)
        self.assertEqual(start["state"], "queued")
        job = self.take()
        data = job["data"]
        self.assertEqual(data["import"],start["run_id"])
        self.assertEqual(data["sol_history"],[])
        self.assertEqual(data["sol_spent"],0)
        if while_running:
            while_running()
        guard = lambda:self.db.guard(job["ticket"],"current")
        stage = sol_evidence.source_stage(data, guard)
        self.assertEqual(len(stage["cards"]),1)
        self.assertIn("Pottery",stage["cards"][0]["context"])
        body = self.accepted()
        if references:
            body["inventory"]["claims"] = [
                dict(r="interest", f="concept", b="focus", items=["6:1|Porcelain"])]
        # The synthetic Amazon fixture is a single item. Bind the existing
        # four-way test proposals to that one piece of evidence.
        for c in body["plan"]["claims"]:
            c["e"] = [1]
        for q in body["plan"]["questions"]:
            q["witness"] = 1
        reader = Mock(return_value=body)
        self.reserve(job)
        result = sol_student.source(data,stage,reader,guard)
        if references:
            self.assertEqual(result["record"]["format"], "refs-v1")
            self.assertEqual(result["record"]["policy"], "breadth-v1")
        reader.assert_called_once()
        invalid = deepcopy(result)
        invalid["deck"]["nodes"][0]["next"]["skip"] = 1
        self.assertFalse(self.complete(job,invalid))
        self.assertFalse(self.complete(job,result,1201))
        self.assertTrue(self.complete(job,result))
        self.assertFalse(self.complete(job,result))
        status = "campus_anchors_status($1)"
        self.assertNotIn("deck",self.read(status,"amazon",owner=self.other))
        reply = self.read(status,"amazon")
        self.assertEqual(set(reply),{"run_id","state","revision","deck"})
        self.assertEqual(reply["state"],"ready")
        self.assertEqual(reply["deck"],result["deck"])
        self.assertNotEqual(job["ticket"],reply["deck"]["ticket"])
        self.assertEqual(reply["deck"]["ticket"],data["import"])
        self.assertEqual(reply["deck"]["limit"],3)
        return reply

    def test_student_references_survive_storage_and_rollback_to_legacy_generation(self):
        path = ["yes","yes"]
        with patch.dict(os.environ, WRITTEN_PROFILE_STUDENT_SCHEMA="student_private"):
            os.environ.pop("WRITTEN_STUDENT_CLAIM_REFS", None)
            source = self.source(references=True)
            self.assertEqual(self.commit(source, path), "complete")
            saved, = self.sql("select sol_record->>'format' as fmt from private.campus_anchors")
            self.assertEqual(saved["fmt"], "refs-v1")
            os.environ["WRITTEN_STUDENT_CLAIM_REFS"] = "0"
            self.exercise_profile(path)

    def test_all_source_branches_then_joint_and_current_memories(self):
        source = self.source()
        for path in (["yes"],["yes","yes","yes"],["bad"],[]):
            self.assertEqual(self.commit(source,path),"denied")
        self.assertEqual(self.commit(source,["yes","yes"],self.other),"denied")
        self.assertEqual(self.commit(dict(source,revision="0"*64),["yes","yes"]),"denied")
        # Rewind only the disposable database. Each branch runs against the
        # same sealed deck and a fresh, unsubmitted path.
        for vote, expected in (("yes",1),("favourite",1),("no",2),("skip",3)):
            with self.subTest(vote=vote):
                self.sql("begin")
                try:
                    path = [vote, "yes"]
                    self.assertEqual(self.commit(source,path),"complete")
                    self.assertEqual(self.commit(source,path),"complete")
                    self.assertEqual(self.commit(source,[vote,"no"]),"denied")
                    selected, = self.sql("select answers,sol_path from private.campus_anchors")
                    self.assertEqual(selected["sol_path"], path)
                    self.assertEqual(selected["answers"][1]["question"],
                                     source["deck"]["nodes"][expected-1]["question"])
                    self.exercise_profile(path)
                finally:
                    self.sql("rollback")

    def test_joint_branch_effects_and_retractable_global_denial(self):
        path = ["yes","yes"]
        self.assertEqual(self.commit(self.source(),path),"complete")
        for choice in ("no","favourite","skip"):
            with self.subTest(choice=choice):
                self.sql("begin")
                try:
                    self.exercise_profile(path,joint_vote=choice)
                finally:
                    self.sql("rollback")

    def exercise_profile(self,path, *, revoke=None,joint_vote="yes"):
        import sol_evidence, sol_publication, sol_student
        self.assertEqual(self.profile_request(),"queued")
        job = self.take()
        data, ticket = job["data"], job["ticket"]
        self.assertEqual(data["sol_spent"],750)
        previous_source, = data["sol_history"]
        self.assertEqual(previous_source["path"],path)
        self.assertEqual(previous_source["source"],"amazon")
        self.assertEqual(bool(data["corrections"]),path[0]=="no")
        self.assertEqual([a["answer"] for a in data["anchors"]],path)
        guard = lambda:self.db.guard(ticket,"current")
        phase = lambda n:self.worker("campus_profile_guard($1,'phase',$2)",ticket,n)
        self.assertTrue(phase(2))
        stages, meta = sol_evidence.full_stages(data,self.app.archive,guard,reserve=None,record=None)
        self.assertEqual([s["id"] for s in stages],["amazon","chewy","combined"])
        self.assertTrue(phase(3))
        self.reserve(job)
        # Source two has unreviewed, eligible evidence. Joint discovery can use
        # its observations but must not create testimony for it.
        body = self.empty()
        plan, original = body["plan"],self.accepted()["plan"]
        plan["claims"] = [dict(original["claims"][2],s="Dog photography",e=[1,2])]
        plan["questions"] = [dict(original["questions"][2],question="Do you enjoy dog photography?",
                                  witness=1,detail="dog photography",after_no=[])]
        plan["groups"] = [original["groups"][2]]
        def answer(deck, keys):
            poll = "campus_sol_joint($1,$2)"
            public = "campus_sol_joint($1)"
            pending = json.dumps(dict(deck=deck,keys=keys))
            if revoke == "initial":
                with self.assertRaisesRegex(RuntimeError,"Missing joint plan"):
                    self.worker(poll,ticket,None)
                self.assertEqual(self.read("revoke_campus_anchors($1)","amazon"),{"state":"revoked"})
            self.assertEqual(self.worker(poll,ticket,pending),{"state":"waiting"})
            if revoke == "waiting":
                self.assertEqual(self.read(public,self.app.batch)["state"],"ready")
                self.assertEqual(self.read("revoke_campus_anchors($1)","amazon"),{"state":"revoked"})
                self.assertEqual(self.read(public,self.app.batch)["state"],"unavailable")
            self.assertEqual(self.worker(poll,ticket,None),{"state":"waiting"})
            self.assertEqual(self.read(public,self.app.batch,owner=self.other),{"state":"unavailable"})
            ready = self.read(public,self.app.batch)
            self.assertEqual(ready["deck"],deck)
            self.assertEqual(deck["limit"],8)
            self.assertEqual(self.commit(ready,["yes"],self.other),"denied")
            self.assertEqual(self.commit(ready,[joint_vote]),"complete")
            self.assertEqual(self.commit(ready,[joint_vote]),"complete")
            resolved = self.worker(poll,ticket,None)
            self.assertEqual(resolved,{"state":"complete","path":[joint_vote]})
            return resolved["path"]
        response = Mock(side_effect=answer)
        reader = Mock(return_value=body)
        if revoke:
            with self.assertRaisesRegex(RuntimeError,"Stale interview"):
                sol_student.joint(data,stages,reader,guard,response)
            response.assert_called_once()
            self.assertTrue(self.db.guard(ticket,"hold"))
            self.assertEqual(self.app.status(),"held")
            self.assertEqual(self.sql("select sol_deck from private.campus_profile_runs"),
                             [{"sol_deck":None}])
            return
        played = sol_student.joint(data,stages,reader,guard,response)
        reader.assert_called_once()
        response.assert_called_once()
        self.assertTrue(phase(4))
        directory = self.app.store.directory(ticket)
        publication = sol_publication.publish(data,meta,played,directory=directory)
        self.assertTrue(self.complete(job,publication))
        self.assertEqual(self.app.status(),"complete")
        self.assertEqual(self.sql("select sol_spent from private.campus_profile_routes"),[{"sol_spent":1500}])
        def page(owner):
            return self.app.rpc("select (select payload from api.personality_claim_review($1)) as payload",
                                [self.app.batch],owner=owner)["payload"]
        self.assertIsNone(page(self.other))
        report = page(self.app.owner)
        self.assertTrue(report["ready"])
        self.assertEqual(len(report["items"]),len(publication["claims"]))
        self.assertFalse(any(c["question"] for c in report["items"]))
        self.assertEqual(sum(c["favourite"] for c in report["items"]),
                         int(path[0]=="favourite")+int(joint_vote=="favourite"))
        if joint_vote=="no":
            self.assertFalse(any(c["label"]=="Dog photography" for c in report["items"]))
            sql = "select coalesce(jsonb_agg(c),'[]') as items from api.campus_corrections() c where source='global'"
            correction, = self.app.rpc(sql,[])["items"]
            self.assertEqual(correction["question"],"Do you enjoy dog photography?")
            self.assertEqual(self.app.rpc(sql,[],owner=self.other)["items"],[])
            self.assertTrue(self.read("retract_campus_correction($1)",correction["id"]))
            self.assertEqual(self.app.rpc(sql,[])["items"],[])
            return
        joint, = [c for c in report["items"] if c["label"]=="Dog photography"]
        self.assertEqual(joint["answer"],None if joint_vote=="skip" else "yes")
        self.assertEqual(joint["evidence_count"],2)
        def details(owner, token):
            query = "select (select payload from api.personality_claim_evidence($1,$2,$3)) as evidence"
            return self.app.rpc(query,[self.app.batch,joint["id"],token],owner=owner)["evidence"]
        self.assertIsNone(details(self.other,joint["receipt"]))
        self.assertIsNone(details(self.app.owner,"stale"))
        visible = details(self.app.owner,joint["receipt"])["evidence"]
        self.assertEqual({e["source"] for e in visible},{"amazon","chewy"})
        self.assertTrue(all(set(e)=={"id","source","context","action","date"} for e in visible))
        if path[0]=="no":
            self.assertFalse(any(c["label"]=="Making pottery" for c in report["items"]))

    def test_revoked_deck_is_no_longer_readable_or_answerable(self):
        ready = self.source()
        self.assertEqual(self.pending(),[{"source":"amazon","run_id":ready["run_id"]}])
        self.assertEqual(self.read("revoke_campus_anchors($1)","amazon"),{"state":"revoked"})
        self.assertEqual(self.pending(),[])
        self.assertNotIn("deck",self.read("campus_anchors_status($1)","amazon"))
        self.assertEqual(self.commit(ready,["yes","yes"]),"denied")
        self.assertEqual(self.sql("""select sol_path,sol_deck,sol_record,sol_keys
                                      from private.campus_anchors"""),
                         [dict(sol_path=None,sol_deck=None,sol_record=None,sol_keys=None)])

    def test_revoke_stops_initial_joint_delivery(self):
        path = ["yes","yes"]
        self.assertEqual(self.commit(self.source(),path),"complete")
        self.exercise_profile(path,revoke="initial")

    def test_revoke_stops_joint_poll_and_releases_worker(self):
        path = ["yes","yes"]
        self.assertEqual(self.commit(self.source(),path),"complete")
        self.exercise_profile(path,revoke="waiting")

    def test_second_connection_waits_for_answer_and_preserves_both_prefixes(self):
        import sol_evidence, sol_student
        for role in ("anon","service_role","written_profile_worker"):
            with self.assertRaisesRegex(RuntimeError,"permission denied"):
                self.app.role(role,"select * from api.campus_sol_pending()")
        def blocked():
            self.assertEqual(self.pending(self.other),[])
            self.assertEqual([item["source"] for item in self.pending()],["amazon","chewy"])
            budget = self.app.budget()
            self.assertEqual(self.profile_request(),"source_pending")
            self.assertEqual(self.app.budget(),budget)
            self.assertEqual(self.app.status(),"absent")
            self.sql("update private.campus_profile_pool set next_start=null")
            self.assertEqual(self.db.take(),{})
        def submit_next():
            self.assertEqual(self.profile_request(),"source_pending")
            self.assertEqual(self.read("request_campus_anchors($1,$2)","chewy",ANCHORS)["state"],"queued")
            blocked()
        first = self.source(while_running=submit_next)
        blocked()
        self.assertEqual(self.pending()[0],dict(source="amazon",run_id=first["run_id"]))
        self.assertEqual(self.commit(first,["yes","yes"]),"complete")
        self.assertEqual(self.profile_request(),"source_pending")
        job = self.take()
        data = job["data"]
        self.assertEqual(data["source"],"chewy")
        self.assertEqual(self.pending(),[dict(source="chewy",run_id=data["import"])])
        self.assertEqual([s["path"] for s in data["sol_history"]],[["yes","yes"]])
        self.reserve(job)
        guard = lambda:self.db.guard(job["ticket"],"current")
        stage = sol_evidence.source_stage(data,guard)
        reader = Mock(return_value=self.empty())
        result = sol_student.source(data,stage,reader,guard)
        reader.assert_called_once()
        self.assertTrue(self.complete(job,result))
        self.assertEqual(self.pending(),[])
        self.assertEqual(self.profile_request(),"queued")
        records = self.take()["data"]["sol_history"]
        self.assertEqual([(r["source"],r["path"]) for r in records],
                         [("amazon",["yes","yes"]),("chewy",[])])

    def test_expired_ready_deck_cannot_block_personality(self):
        source = self.source()
        self.assertEqual(self.profile_request(),"source_pending")
        self.sql("update private.campus_anchors set valid_until=clock_timestamp()-interval '1 second'")
        self.assertEqual(self.pending(),[])
        self.assertEqual(self.commit(source,["yes","yes"]),"denied")
        self.assertEqual(self.profile_request(),"queued")
        self.assertEqual(self.take()["data"]["sol_history"],[])

    def test_personality_without_other_evidence_publishes_an_empty_report_without_calls(self):
        import sol_evidence, sol_publication, sol_student
        self.sql("delete from public.source_connections where user_id=$1 and source<>'chatgpt'",
                 [self.app.owner])
        self.assertEqual(self.profile_request(["chatgpt"]),"queued")
        job = self.take()
        data, ticket = job["data"],job["ticket"]
        guard = lambda:self.db.guard(ticket,"current")
        phase = lambda n:self.worker("campus_profile_guard($1,'phase',$2)",ticket,n)
        self.assertTrue(phase(2))
        stages, meta = sol_evidence.full_stages(data,self.app.archive,guard,reserve=None,record=None)
        self.assertTrue(phase(3))
        provider = Mock(side_effect=AssertionError("No eligible independent evidence"))
        played = sol_student.joint(data,stages,provider,guard,provider)
        self.assertEqual(played,[])
        provider.assert_not_called()
        self.assertTrue(phase(4))
        report = sol_publication.publish(data,meta,played,directory=self.app.store.directory(ticket))
        self.assertEqual(report["claims"],[])
        self.assertFalse(self.complete(job,dict(report,claims=[{"model":"gpt-6.2-sol"}]),0))
        self.assertTrue(self.complete(job,report,0))
        self.assertEqual(self.app.status(),"complete")
        self.assertEqual(self.sql("select sol_spent from private.campus_profile_routes"),[{"sol_spent":0}])
        page = self.app.rpc("select payload from api.personality_claim_review($1)",[self.app.batch])["payload"]
        self.assertTrue(page["ready"])
        self.assertEqual(page["items"],[])
