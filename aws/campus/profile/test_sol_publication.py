"""Private publication from synthetic accepted-plan replays. No paid calls."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sys
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / directory) for directory in ("aws/private_sol", "aws/experiments/nova")]
import engine
from comparative_selection import Revision
from test_adaptive_plan import fixtures
from test_breadth_plan import empty, item
from test_consolidated_plan import synthetic
from test_sol_anchors import hint

import sol_publication as report


def stage(owner, source, rows, result, history=()):
    return engine.open_stage({"id": source, "cards": rows}, list(history), owner,
                             lambda *_: deepcopy(result), lambda: True, comparative=Revision.BREADTH)


def accepted():
    body = synthetic()
    body["inventory"]["claims"] = [item(6,"concept focus|Porcelain")]
    return body


def settled(owner, votes=("favourite", "yes"), *, result=None):
    first = stage(owner, "amazon", fixtures(), result or accepted())
    source = engine.finish(first, votes)
    final = stage(owner, "combined", [hint()], empty(), [source])
    return [source, engine.finish(final, [])]


def ticket(owner, batch, revision):
    return {"pipeline":report.anchor_review.SOL_PIPELINE, "sol_policy":report.anchor_review.SOL_POLICY,
            "sources":["amazon","chatgpt"], "import":batch, "owner":owner, "revision":revision}


class Publication(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.owner = str(uuid4())
        self.data = ticket(self.owner, str(uuid4()), "a"*64)
        self.meta = dict(provider="chatgpt", detail_sha256="b"*64)
        self.played = settled(self.owner)

    def test_durable_joint_denial_filters_only_the_same_proposition(self):
        before = report.publish(self.data, self.meta, self.played)["claims"]
        denied = next(c for c in before if c["sol_proposition"] and not c.get("sol_answer"))
        data = dict(self.data,sol_denials=[denied["sol_proposition"]])
        after = report.publish(data,self.meta,self.played)["claims"]
        self.assertEqual({c["id"] for c in after},{c["id"] for c in before}-{denied["id"]})
        with self.assertRaises(ValueError):
            report.publish(dict(data,sol_denials=["wrong"]),self.meta,self.played)

    def test_typed_claims_only_direct_positive_confirmations_and_receipts(self):
        value = report.publish(self.data, self.meta, self.played)
        self.assertEqual(value, report.publish(self.data, self.meta, self.played))
        self.assertEqual(value["questions"], [])
        claims = value["claims"]
        self.assertEqual(len(claims), 6)
        self.assertEqual(len({c["receipt"] for c in claims}), len(claims))
        activity = {c["term_action"]:c for c in claims if c["kind"] == "experience"}
        self.assertEqual(set(activity), {"experience","habit"})
        self.assertEqual({c["term_id"] for c in activity.values()}, {activity["habit"]["term_id"]})
        self.assertNotEqual(activity["experience"]["id"], activity["habit"]["id"])
        self.assertEqual(activity["experience"]["sol_answer"], "favourite")
        self.assertEqual(activity["habit"]["sol_answer"], "yes")
        for c in claims:
            self.assertEqual(c["confidence"], "supported" if c["kind"]=="experience" else "tentative")
            self.assertEqual(c["id"], "K"+c["sol_proposition"][:32])
            for e in c["evidence"]:
                self.assertEqual(set(e), {"id","action","context","source","date"})
                self.assertTrue(e["id"].startswith("E"))
                self.assertLessEqual(len(e["context"]), 320)
        replay = report.publish(dict(self.data, revision="c"*64), self.meta, self.played)
        self.assertNotEqual(replay["digest"], value["digest"])
        self.assertEqual(replay["claims"][0]["id"], claims[0]["id"])
        self.assertNotEqual(replay["claims"][0]["receipt"], claims[0]["receipt"])

    def test_denial_skip_and_correction_are_scoped(self):
        for vote in ("no","skip"):
            value = report.publish(self.data, self.meta, settled(self.owner, (vote,"skip")))
            self.assertFalse(any("sol_answer" in c for c in value["claims"]))
            self.assertFalse(any(c["term_action"]=="habit" for c in value["claims"]))
            self.assertEqual(any(c["label"]=="Making pottery" for c in value["claims"]), vote=="skip")
            self.assertEqual(any(c["label"]=="Glazing" for c in value["claims"]), vote=="skip")
        c = self.played[0].review().claims[0]
        no = dict(question=c["question"], source="amazon", revision="1"*64,
                  id=report.swipe_receipts.question_id(c["question"]), answer="no",
                  proposition=report.proposition(c))
        blocked = report.publish(dict(self.data, corrections=[no]), self.meta, self.played)
        self.assertFalse(any(v["sol_proposition"]==no["proposition"] for v in blocked["claims"]))
        self.assertFalse(any(v["term_action"]=="habit" for v in blocked["claims"]))
        self.assertTrue(any(v["label"]=="Porcelain" for v in blocked["claims"]))
        restored = report.publish(dict(self.data, corrections=[]), self.meta, self.played)
        self.assertTrue(any(v["sol_proposition"]==no["proposition"] for v in restored["claims"]))

    def test_no_source_or_global_claim_from_context_or_work(self):
        body = accepted()
        body["plan"]["groups"][3]["scope"] = "instrumental"
        value = report.publish(self.data, self.meta, settled(self.owner, result=body))
        self.assertFalse(any(v["label"]=="Marine birds" for v in value["claims"]))
        source, joint = self.played
        state = source.review()
        row = dict(state.claims[-2], relation="context")
        state.claims[-2] = row
        self.assertNotIn(row,[c for c,_ in report._claims(state)])
        with self.assertRaises(ValueError):
            report.publish(self.data, self.meta, [report.core.Interview(state,None), joint])
        self.assertEqual(report.publish(self.data, self.meta, [])["claims"], [])

    def test_health_does_not_contribute_to_claims_or_report_fingerprint(self):
        card = dict(id="health1",source="health",date=None,event=None,
                    action="Daily step totals",context="Total 100")
        health = engine.finish(stage(self.owner,"health",[card],empty()), [])
        result = report.publish(self.data, self.meta, self.played)
        self.assertEqual(report.publish(self.data, self.meta, [health,*self.played]), result)

    def test_identity_preserves_punctuation_form_relation(self):
        base = dict(form="concept", relation="interest", subject="X#")
        variants = [base,dict(base,subject="X++"),dict(base,form="work"),dict(base,relation="preference")]
        self.assertEqual(len(set(map(report.proposition, variants))), 4)
        self.assertEqual(report.proposition(base), report.proposition(dict(base,subject="x#")))

    def test_typed_denial_cannot_affect_an_out_of_scope_or_different_proposition(self):
        claim = self.played[0].review().claims[0]
        baseline = report.publish(self.data, self.meta, self.played)
        for prop, source in ((report.proposition(dict(claim,relation="context")),"amazon"),
                             (report.proposition(claim),"youtube")):
            no = dict(id="Q"+prop[:24], proposition=prop, question=claim["question"],
                      source=source, revision="1"*64, answer="no")
            self.assertEqual(report.publish(dict(self.data,corrections=[no]),self.meta,self.played),
                             baseline)

    def test_wrong_owner_lease_scope_phase_or_testimony_rejected(self):
        source, joint = self.played
        for edit in (dict(owner=str(uuid4())), dict(sources=["chatgpt"]), dict(pipeline="elsewhere"),
                     dict(sol_policy=None), dict(revision=""), {"import":"invalid"}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                report.publish(dict(self.data,**edit), self.meta, self.played)
        invalid = [replace(joint.review(), history=[]), replace(joint.review(), queue=[{}]),
                   replace(joint.review(), cards=joint.review().cards[::-1])]
        invalid += [replace(source.review(), status={}), replace(source.review(), owner=None)]
        for state in invalid:
            bad = report.core.Interview(state,None)
            with self.assertRaises(ValueError):
                report.publish(self.data, self.meta, [source,bad] if state.global_phase else [bad,joint])
        with self.assertRaises(ValueError):
            report.publish(self.data, self.meta, [source])

    def test_independent_joint_claim_combines_exact_witnesses(self):
        self.data["sources"].append("youtube")
        first = self.played[0]
        other = dict(id="other",event="other",source="youtube",action="Liked video",
                     context="Ceramics workshop",date=None)
        second = engine.finish(stage(self.owner,"youtube",[other],empty(),[first]), [])
        result = empty()
        result["inventory"]["claims"] = [item(1, "concept focus|Ceramics", e=(1,5))]
        global_stage = stage(self.owner, "combined", [hint()], result, [first,second])
        value = report.publish(self.data, self.meta, [first,second,engine.finish(global_stage,[])])
        joint, = [c for c in value["claims"] if c["label"]=="Ceramics"]
        self.assertEqual([e["source"] for e in joint["evidence"]], ["amazon","youtube"])
        self.assertNotIn("sol_answer", joint)


@skipUnless(os.getenv("WRITTEN_PGLITE"), "requires disposable local PGlite")
class SQL(TestCase):
    def test_ordinary_student_claim_review_preserves_direct_answers(self):
        from test_profile_contract import ProfileFixture
        from test_fixture import _part
        f = ProfileFixture()
        self.addCleanup(f.doClassCleanups)
        f.setUpClass()
        f.sql(_part(524, "create or replace function api.edit_personality_claim(",
                    "-- Deliver a current claim report"))
        f.sql(Path(__file__).with_name("sol_memory.sql").read_text())
        self.addCleanup(f.doCleanups)
        # The old campus-v1 transaction and the direct API use the same investigator
        # model label. Only exercise the writer/readback contract in this fixture.
        with patch.dict(os.environ, WRITTEN_PROFILE_MODE="campus-v1"):
            f.setUp()
        job = f.store.take()
        t = UUID(job["ticket"])
        data = job["data"]
        row, = [c for c in data["records"] if c["source"]=="chatgpt"]
        metadata = dict(provider=row["extra"]["provider"],
                        detail_sha256=sha256(row["detail"].encode()).hexdigest())
        data.update(pipeline=report.anchor_review.SOL_PIPELINE, sol_policy=report.anchor_review.SOL_POLICY)
        result = report.publish(data, metadata, settled(f.owner))
        self.assertTrue(f.store.guard(t, "send"))
        self.assertTrue(f.store.complete(t,result))
        def page(owner):
            try:
                return f.sql(f"""set role authenticated;
                    select set_config('request.jwt.claim.sub','{owner}',false);
                    select payload from api.personality_claim_review('{f.batch}')""")
            finally:
                f.sql("reset role")
        self.assertFalse(any(r["payload"]["ready"] for r in page(uuid4())))
        page_data, = page(f.owner)
        self.assertTrue(page_data["payload"]["ready"])
        items = page_data["payload"]["items"]
        self.assertEqual(len(items),len(result["claims"]))
        self.assertEqual(sum(v["favourite"] for v in items),1)
        self.assertEqual(sum(v["answer"]=="yes" for v in items),2)
        self.assertFalse(any(v["question"] for v in items))
        fav, = [v for v in items if v["favourite"]]
        with self.assertRaisesRegex(RuntimeError, "sol_memory_identity"):
            f.sql(f"""update private.personality_claims set sol_proposition=repeat('c',64)
                       where claim_id='{fav["id"]}'""")
        try:
            result = f.sql(f"""set role authenticated;
                select set_config('request.jwt.claim.sub','{f.owner}',false);
                select api.edit_personality_claim('{f.batch}','{fav["id"]}','{fav["receipt"]}',
                    'no','','{uuid4()}') as ok""")
            self.assertTrue(result[0]["ok"])
        finally:
            f.sql("reset role")
        updated, = [v for v in page(f.owner)[0]["payload"]["items"] if v["id"]==fav["id"]]
        self.assertEqual(updated["answer"],"no")
        self.assertFalse(updated["favourite"])
