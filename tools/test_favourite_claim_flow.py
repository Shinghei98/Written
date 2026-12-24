"""Synthetic swipe through the real RPC, Memories, grant-scoped labels and future Sol input."""
import json
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from psycopg.types.json import Jsonb

import card_delivery
import card_learning
import claim_review
import direct_claims
import personality_worker as worker
import run_sol_analysis as sol
import sol_wire
import swipe_feedback
import swipe_receipts as receipts
from test_composition_contract import finding, packet


class FavouriteFlow(TestCase):
    def setUp(self):
        self.enterContext(patch.object(sol, "_codex", side_effect=AssertionError("No model calls")))
        self.rows = [dict(id="p1", source="photos", action="Saved", context="Fictional pottery workshop",
                          date="2025-04-02", event="class"),
                     dict(id="p2", source="photos", action="Saved", context="Fictional ecology talk",
                          date="2025-04-03", event="talk")]

    def test_feedback_is_context_only_and_bound_to_the_global_request(self):
        question = "Have you ever tried pottery making?"
        blind = direct_claims.investigation(self.rows)
        regular, starred = [direct_claims.investigation(self.rows, confirmed_swipes=((question, flag),))
                            for flag in (False, True)]
        keys = {sol._request_key(job)[0] for job in (blind, regular, starred)}
        self.assertEqual(len(keys), 3)
        self.assertEqual(regular.payload, blind.payload)
        self.assertNotIn("prior_confirmations", blind.prompt())
        for job, answer in ((regular, "True"), (starred, "Favourite")):
            data = json.loads(job.prompt().split("Untrusted JSON data follows:")[-1])
            self.assertEqual(data.pop("prior_confirmations"), [{"question": question, "answer": answer}])
            self.assertEqual(data, blind.payload)
            self.assertEqual(sol._validate(job, {"findings": []}), sol._validate(blind, {"findings": []}))

    @skipUnless(os.getenv("WRITTEN_TEST_FAVOURITE_DB") == "1", "opt-in rollback-only database contract")
    def test_accepted_swipes(self):
        project = (Path(__file__).resolve().parents[1]/"supabase/.temp/project-ref").read_text().strip()
        with worker.database(project) as db, db.transaction(force_rollback=True):
            self.check_swipes(db)

    def check_swipes(self, db):
        who, batch = uuid4(), uuid4()
        report, _ = packet(self.rows, finding("activity", "pottery making", 1, enjoyment="targeted"),
                           finding("topic", "ecology", 2))
        raw = receipts._json(report).encode()
        digest = receipts.sha256(raw).hexdigest()
        with TemporaryDirectory() as root:
            cards, view = card_delivery.sealed(raw, digest, root, lambda: None, (), owner=str(who))
        memory = claim_review.inventory(report, digest, (), review=view)

        def one(sql, *params):
            return db.execute(sql, params).fetchone()[0]

        db.execute("insert into auth.users(id,email) values(%s,%s)", (who, f"{who}@example.invalid"))
        db.execute("insert into private.collaborators(user_id) values(%s)", (who,))
        db.execute("insert into public.source_connections(user_id,source) values(%s,'chatgpt')", (who,))
        db.execute("""insert into storage.objects(bucket_id,name,owner_id,version)
                      values('library-photos',%s,%s,'1')""", (f"{who}/internal-import.json", str(who)))
        for dtype, extra in (("personality_v4", {}), ("personality_result", {"prediction_sha256": digest})):
            db.execute("""insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
                          values(%s,'chatgpt',%s,'current','Synthetic',%s,now())""",
                       (who, dtype, Jsonb(dict(extra, import_id=str(batch)))))
        db.execute("set constraints all immediate")
        revision = one("select private.personality_revision(%s)", who)
        # Only a completed fixture exists inside this uncommitted transaction.
        db.execute("""insert into private.personality_jobs(user_id,import_id,revision,ready_at,completed_at)
                      values(%s,%s,%s,now(),now())""", (who, batch, revision))
        one("select set_config('written.card_selection',private.personality_card_selection(),true)")
        self.assertTrue(worker._replace_questions(db, who, batch, revision, cards, digest, memory))
        one("select set_config('request.jwt.claim.sub',%s,true)", str(who))
        parent, child, plain = [next(c for c in cards if c["intent"] == kind)
                                for kind in ("activity_experience", "activity_preference", "concept_preference")]

        def rpc(statement, *args):
            db.execute("set local role authenticated")
            try:
                return one(statement, *args)
            finally:
                db.execute("reset role")

        def token(card):
            return one("select id from api.personality_questions(%s) where question=%s", batch, card["question"])

        parent_token = token(parent)
        for _ in range(2):
            self.assertTrue(rpc("select api.favourite_personality_question(%s,%s)", batch, parent_token))
        self.assertFalse(rpc("select api.answer_personality_question(%s,%s,true)", batch, parent_token))
        self.assertTrue(rpc("select api.answer_personality_question(%s,%s,true)", batch, token(plain)))
        self.assertTrue(rpc("select api.answer_personality_question(%s,%s,false)", batch, token(child)))

        def memories():
            return {i["id"]: i for i in rpc("select payload from api.personality_claim_review(%s)", batch)["items"]}

        def claim_id(card):
            return "K" + card["ontology_trace"]["proposition"][:32]

        def edit(qid, op):
            self.assertTrue(rpc("select api.edit_personality_claim(%s,%s,%s,%s,'',%s)",
                                batch, qid, memories()[qid]["receipt"], op, uuid4()))

        def prior():
            return dict(worker.confirmed_swipes(db, who, {"photos"}))

        grant = dict(owner=str(who), split="development", collaborator=True, card_training=True,
                     inputs={revision: dict(purpose="training", sources=["photos"])})
        def labels():
            result, counts = swipe_feedback.collect(db, {"fixture": grant}, "development")
            self.assertEqual(len(result), counts["effective_labels"])
            return {r["card"]["id"]: r for r in result}

        items = memories()
        for c in (parent, plain):
            for key in (c["id"], claim_id(c)):
                self.assertEqual((items[key]["answer"], items[key]["favourite"]), ("yes", c is parent))
        self.assertEqual((items[child["id"]]["answer"], items[child["id"]]["favourite"]), ("no", False))
        self.assertEqual(prior(), {parent["question"]: True, plain["question"]: False})
        self.assertFalse(worker.confirmed_swipes(db, uuid4(), {"photos"}))
        self.assertFalse(worker.confirmed_swipes(db, who, set()))
        effective = labels()
        self.assertEqual(len(effective), 3)
        self.assertEqual({k for k,v in effective.items() if v["favourite"]}, {parent["id"]})
        self.assertEqual(card_learning.target(effective[parent["id"]], "experience"), 1)
        self.assertIsNone(card_learning.target(effective[parent["id"]], "interest"))
        # Capture exactly what the normal worker would send, before any model transport.
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = SimpleNamespace(owner=who, connection=lambda: nullcontext(db),
                                      cache_root=root, cache_secret=b"fictional worker secret")
            session = worker.Project.session(project)
            index = {r["id"]: r for r in self.rows}
            with patch.object(session, "observe", return_value=index), \
                    patch.object(session, "read", side_effect=StopIteration) as intercept, \
                    self.assertRaises(StopIteration):
                session.process(root, root, index, lambda: None, {})
            intercept.assert_called_once()
            prompt, _ = sol_wire.request(intercept.call_args.args[0])
        context = json.loads(prompt.split("Untrusted JSON data follows:")[-1])["prior_confirmations"]
        self.assertEqual({r["question"]: r["answer"] for r in context},
                         {parent["question"]: "Favourite", plain["question"]: "True"})
        edit(claim_id(parent), "hide")
        self.assertNotIn(parent["question"], prior())
        self.assertNotIn(parent["id"], labels())
        edit(claim_id(parent), "restore")
        self.assertTrue(prior()[parent["question"]])
        edit(parent["id"], "yes")
        self.assertFalse(prior()[parent["question"]])
        self.assertFalse(memories()[claim_id(parent)]["favourite"])
        self.assertFalse(labels()[parent["id"]]["favourite"])
        edit(parent["id"], "no")
        self.assertNotIn(parent["question"], prior())
        self.assertEqual(labels()[parent["id"]]["response"], "no")
        self.assertEqual(one("select count(*) from private.personality_response_history where user_id=%s", who), 3)
        self.assertEqual(one("select count(*) from private.personality_response_history where user_id=%s and favourite", who), 1)
