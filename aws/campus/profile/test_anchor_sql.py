"""Source card RPCs, pool and global admission in one disposable, isolated PGlite."""
import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from uuid import uuid4

POLICY = "campus-anchors-us-v1"
PHOTO_POLICY = "campus-photo-anchors-us-v2"
ONE_PHOTO = {"images": 1, "counts": {"pottery": 1}}


def invalid_photo_samples():
    # SQL and worker independently validate the same wire constraints.
    yield from (None, [], [["dog"]], {}, {"images": 1}, {"counts": {"dog": 1}}, dict(ONE_PHOTO, identifier="forbidden"))
    for n in (None, 0, -1, 1.1, "1", True, 2):
        yield dict(ONE_PHOTO, images=n)
        yield dict(ONE_PHOTO, counts={"dog": n})
    for name in ("", "dog/id", "Dog", "a"*65):
        yield dict(ONE_PHOTO, counts={name: 1})
    for counts in ([], {}, dict.fromkeys("abcde", 1)):
        yield dict(ONE_PHOTO, counts=counts)
    yield {"images": 5000, "counts": {"a"*58 + str(i): 1 for i in range(5000)}}


def node(key, yes=None, no=None, skip=None):
    return {"id": key, "yes": yes, "no": no, "skip": skip}


REPORT = {
    "questions": [{"id": key, "question": f"Do you enjoy {key}?"} for key in ("chess", "opera", "running")],
    "tree": node("chess", yes=node("opera"), no=node("running"), skip=node("opera", yes=node("running"))),
}


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == "campus-us-sol61",
            "requires the local PGlite package and US mode")
class AnchorSQL(TestCase):
    def setUp(self):
        # Only the PGlite test stage includes the dispatch and hosted fixtures.
        # Profile-only discovery must still run the independent worker tests.
        from aws.campus.budget import test_budget as budget

        f = budget.Spending()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.app, self.sql, self.event = f.app, f.sql, uuid4()
        self.store = self.app.store
        for name in ("warm_pool", "warm_dispatch", "anchors"):
            self.sql(Path(__file__).with_name(name+".sql").read_text())
        f.ready()
        self.event_ready()

    def event_ready(self):
        self.sql("""insert into private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,
                          max_active,launches_left,paused,starts_per_minute)
                    values($1,now()-interval '10 minutes',now()-interval '1 minute',
                           now()+interval '45 minutes',2,4,false,8)""", [str(self.event)])
        self.sql("""update private.campus_profile_dispatch set remaining=10;
                    update private.campus_profile_budget set jobs_left=6,calls_left=15""")
        self.app.role("anon", "select public.written_profile_pool_dispatch($1,$2,0,2)",
                      self.app.token, str(self.event))
        self.assertEqual(self.store.pool_take(self.event), {})

    def enable(self):
        self.sql("update private.campus_profile_routes set anchor_jobs_left=3,anchors_enabled=true")

    def enable_swipes(self):
        from test_fixture import _part
        self.sql(_part(524, "create function private.personality_policy_cards", "create function api.personality_questions"))
        self.sql(_part(533, "create or replace function private.record_personality_response", "notify pgrst"))
        self.sql(_part(506, "create or replace function api.answer_personality_question", "notify pgrst"))

    def swipe(self, answer):
        card = self.sql("select card_id from private.personality_questions order by ordinal limit 1")[0]["card_id"]
        return self.app.rpc("select api.answer_personality_question($1,$2,$3) as ok",
                            [self.app.batch, card, {"yes": True, "no": False}[answer]])["ok"]

    def corrections(self, owner=None):
        return self.app.rpc("select coalesce(jsonb_agg(c),'[]') as a from api.campus_corrections() c",
                            [], owner=owner)["a"]

    def retract(self, correction, owner=None):
        return self.app.rpc("select api.retract_campus_correction($1) as ok", [correction], owner=owner)["ok"]

    def request(self, source="amazon", policy=POLICY, owner=None):
        return self.app.rpc("select api.request_campus_anchors($1,$2) as a", [source, policy], owner=owner)["a"]

    def inventory(self, images="5000"):
        selection = str(uuid4())
        self.sql("""insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                    values($1,'photos',1,now())""", [self.app.owner])
        self.sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
                    values ($1,'photos','photo_summary','library','Photo library',$2::jsonb,now()),
                           ($1,'photos','photo_label','stale','must not be sent','{}',now())""",
                 [self.app.owner, json.dumps({"sample": selection, "images": images})])
        return selection

    def photos(self, selection, sample=ONE_PHOTO, remaining=30000, policy=PHOTO_POLICY, owner=None):
        return self.app.rpc("select api.request_campus_photo_anchors($1,$2::jsonb,$3,$4) as a",
                            [selection, json.dumps(sample), remaining, policy], owner=owner)["a"]

    def profile(self, policy=POLICY):
        return self.app.rpc("select state from api.request_campus_anchor_profile($1,$2,$3,$4)",
                            [self.app.batch, None, ["amazon", "chatgpt", "chewy"], policy])["state"]

    def status(self, source="amazon", owner=None):
        return self.app.rpc("select api.campus_anchors_status($1) as a", [source], owner=owner)["a"]

    def answer(self, run_id, key, answer, owner=None):
        return self.app.rpc("select api.answer_campus_anchor($1,$2,$3) as a",
                            [run_id, key, answer], owner=owner)["a"]

    def revoke(self, source="amazon"):
        return self.app.rpc("select api.revoke_campus_anchors($1) as a", [source])["a"]

    def take(self):
        self.sql("update private.campus_profile_pool set next_start=null")
        return self.store.pool_take(self.event)

    def finish(self, report=REPORT):
        job = self.take()
        t = job["ticket"]
        self.assertTrue(self.store.guard(t, "send"))
        self.assertTrue(self.store.guard(t, "send"))
        self.assertFalse(self.store.guard(t, "send"))
        self.assertTrue(self.store.complete(t, report))
        self.assertFalse(self.store.complete(t, report))
        return job["data"]

    def test_delivery_and_global_snapshot(self):
        self.enable()
        grant = self.request()
        self.assertEqual(grant["state"], "queued")
        run = grant["run_id"]
        self.assertEqual(self.request(), grant)
        self.assertEqual(self.app.budget(), {"jobs_left": 5, "calls_left": 13})
        data = self.finish()
        self.assertEqual((data["kind"], data["source"], data["import"]), ("source", "amazon", run))
        self.assertEqual({r["source"] for r in data["records"]}, {"amazon"})
        self.assertEqual(self.status(), {"state": "ready", "run_id": run, "id": "chess", "question": "Do you enjoy chess?"})
        self.assertEqual(self.answer(run, "chess", "skip")["id"], "opera")
        self.assertEqual(self.answer(run, "opera", "favourite")["id"], "running")
        self.assertEqual(self.answer(run, "running", "no")["state"], "complete")
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.app.counters()["reserved_calls"], 3)
        self.assertEqual(self.app.budget(), {"jobs_left": 4, "calls_left": 10})
        global_job = self.take()
        self.assertEqual(global_job["data"]["anchors"], [
            {"id": k, "source": "amazon", "revision": data["revision"], "question": f"Do you enjoy {k}?", "answer": answer}
            for k, answer in (("chess", "skip"), ("opera", "favourite"), ("running", "no"))])
        self.assertTrue(self.store.guard(global_job["ticket"], "send"))
        self.assertEqual(self.revoke()["state"], "revoked")
        self.assertFalse(self.store.guard(global_job["ticket"], "send"))

    def test_only_private_global_handoff_keeps_proposition_after_deck_retirement(self):
        from written_ontology.normalize import stable_hash
        from written_ontology.question_concepts import proposition, question_id

        upgrade = Path(__file__).with_name("anchor_answer_scope.sql").read_text()
        self.sql(upgrade)
        self.sql(upgrade)
        self.enable()
        run = self.request()["run_id"]
        cards = []
        for text in ("Do you buy these supplies for your own projects?",
                     "Do these orders mainly replace supplies you used up?",
                     "Have you tried making pottery?"):
            cards.append(dict(id=question_id(text), question=text))
        for q in cards[:2]:
            q["proposition"] = stable_hash("source-context-v1", *proposition(q["question"]))
        a, b, c = (q["id"] for q in cards)
        data = self.finish(dict(questions=cards, tree=node(a, yes=node(b, no=node(c)))))
        for q, vote in zip(cards, ("yes", "no", "favourite")):
            self.assertEqual(self.status(), dict(state="ready", run_id=run, id=q["id"], question=q["question"]))
            reply = self.answer(run, q["id"], vote)
            self.assertNotIn("proposition", reply)
            self.assertEqual(self.answer(run, q["id"], vote), reply)
        correction, = self.corrections()
        self.assertEqual(correction["question"], cards[1]["question"])
        self.assertNotIn("proposition", correction)
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.sql("select propositions from private.campus_anchors"), [dict(propositions={})])
        payload = self.take()["data"]
        expected = [dict(q, source="amazon", answer=vote, revision=data["revision"])
                    for q, vote in zip(cards, ("yes", "no", "favourite"))]
        self.assertEqual(payload["anchors"], expected)
        self.assertEqual(payload["corrections"], [expected[1]])

    def test_answer_upgrade_does_not_rewrite_old_votes_or_resurrect_retractions(self):
        self.enable()
        run = self.request()["run_id"]
        cards = [dict(q, proposition=f"{i:064x}") for i, q in enumerate(REPORT["questions"])]
        self.finish(dict(REPORT, questions=cards))
        self.answer(run, "chess", "skip")
        self.sql(Path(__file__).with_name("anchor_answer_scope.sql").read_text())
        self.answer(run, "opera", "favourite")
        self.answer(run, "running", "no")
        self.assertTrue(self.retract(self.corrections()[0]["id"]))
        self.assertEqual(self.profile(), "queued")
        data = self.take()["data"]
        self.assertEqual(data["corrections"], [])
        self.assertEqual([(q["answer"], q.get("proposition")) for q in data["anchors"]],
                         [("skip", None), ("favourite", cards[1]["proposition"])])

    def test_closed_by_default_original_global_unchanged_and_no_role_bypass(self):
        self.assertEqual(self.request()["state"], "unavailable")
        self.assertEqual(self.status(), {"state": "unavailable"})
        self.assertEqual(self.sql("select * from private.campus_spend_ledger"), [])
        for role in ("anon", "authenticated", "service_role", "written_profile_worker"):
            with self.subTest(role=role), self.assertRaisesRegex(RuntimeError, "permission denied"):
                self.app.role(role, "select * from private.campus_anchors")
            with self.assertRaisesRegex(RuntimeError, "permission denied"):
                self.app.role(role, "select private.campus_profile_pool_take_global(gen_random_uuid())")
            with self.assertRaisesRegex(RuntimeError, "permission denied"):
                self.app.role(role, "select private.anchor_request('photos',null,null,null,null)")
            if role != "authenticated":
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.app.role(role, "select api.request_campus_anchors('amazon','campus-anchors-us-v1')")
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.app.role(role, "select api.request_campus_photo_anchors(null,null,null,null)")
        self.assertEqual(self.profile(), "denied")
        self.assertEqual(self.app.request(), "queued")
        self.assertEqual(self.app.counters()["reserved_calls"], 2)
        self.assertNotIn("anchors", self.take()["data"])

    def test_photo_permission_sample_shape_and_selection(self):
        selection = self.inventory()
        self.assertEqual(self.photos(selection)["state"], "unavailable")
        self.enable()
        self.assertEqual(self.request("photos", PHOTO_POLICY)["state"], "denied")
        self.assertEqual(self.request("photos")["state"], "denied")
        self.assertEqual(self.photos(selection, policy=POLICY)["state"], "denied")
        self.assertEqual(self.photos(selection, owner=str(uuid4()))["state"], "denied")
        self.assertEqual(self.photos(str(uuid4()))["state"], "denied")
        self.assertEqual(self.photos(selection, policy="campus-photo-anchors-us-v1")["state"], "denied")
        for bad in invalid_photo_samples():
            with self.subTest(sample=bad):
                self.assertEqual(self.photos(selection, bad)["state"], "denied")
        excess = {"images": 5001, "counts": {"dog": 5001}}
        self.assertEqual(self.photos(selection, excess)["state"], "denied")
        for bad in (None, -1, 0, 30001):
            self.assertEqual(self.photos(selection, remaining=bad)["state"], "denied")
        self.sql("update private.campus_profile_budget set max_photos=108")
        self.assertEqual(self.photos(selection, {"images": 109, "counts": {"cat": 109}})["state"], "unavailable")
        for bad in (0, 42, "0", "1", "0050", "1.0", "9"*20):
            self.sql("""update public.distilled_records set extra=jsonb_set(extra,'{images}',$1::jsonb)
                         where data_type='photo_summary'""", [json.dumps(bad)])
            self.assertEqual(self.photos(selection, {"images": 2, "counts": {"dog": 1, "cat": 1}})["state"], "denied")
        self.sql("update public.distilled_records set removed_at=now() where data_type='photo_summary'")
        self.assertEqual(self.photos(selection)["state"], "denied")
        self.assertEqual(self.sql("select * from private.campus_spend_ledger"), [])

    def test_timed_photo_counts_frozen_at_handoff_and_answerable_after_deadline(self):
        self.enable()
        selection = self.inventory("25673")
        self.sql("update private.campus_profile_budget set max_photos=1300")
        sample = {"images": 1300, "counts": {"label_" + str(i): 4 for i in range(1300)}}
        grant = self.photos(selection, sample, 14500)
        self.assertEqual(grant["state"], "queued")
        # Retrying with different labels or more time cannot amend this grant.
        self.assertEqual(self.photos(selection), grant)
        self.assertEqual(self.app.budget(), {"jobs_left": 5, "calls_left": 13})
        self.sql("update public.distilled_records set name='irrelevant' where data_type='photo_label'")
        job = self.take()
        self.assertEqual(job["data"]["records"], [])
        self.assertEqual(job["data"]["photo_sample"], sample)
        self.assertNotIn(selection, str(job))
        ticket = job["ticket"]
        self.assertTrue(self.store.guard(ticket, "refresh"))
        self.assertEqual(self.sql("""select photo_sample,expires=prepare_until as bounded,
                                prepare_until<=granted_at+interval '14.5 seconds' as original
                                from private.campus_anchors"""),
                         [{"photo_sample": None, "bounded": True, "original": True}])
        self.assertTrue(self.store.guard(ticket, "send"))
        self.assertTrue(self.store.guard(ticket, "send"))
        self.assertTrue(self.store.complete(ticket, REPORT))
        self.sql("update private.campus_anchors set prepare_until=now()")
        self.assertEqual(self.status("photos")["state"], "ready")
        self.assertEqual(self.answer(grant["run_id"], "chess", "no")["state"], "ready")
        self.assertEqual(self.corrections()[0]["source"], "photos")
        self.sql("update public.distilled_records set extra='{}' where data_type='photo_summary'")
        self.assertEqual(self.status("photos")["state"], "expired")

    def test_photo_deadline_denies_pickup_retry_and_stale_publication(self):
        self.enable()
        selection = self.inventory()
        self.assertEqual(self.photos(selection)["state"], "queued")
        self.sql("update private.campus_anchors set prepare_until=now()")
        self.assertEqual(self.take(), {})
        self.assertEqual(self.photos(selection)["state"], "held")
        self.assertEqual(self.sql("select photo_sample from private.campus_anchors"), [{"photo_sample": None}])
        self.assertEqual(self.app.budget(), {"jobs_left": 5, "calls_left": 13})
        replacement = str(uuid4())
        self.sql("""update public.distilled_records set extra=jsonb_set(extra,'{sample}',to_jsonb($1::text))
                    where data_type='photo_summary'""", [replacement])
        self.assertEqual(self.photos(replacement)["state"], "queued")
        ticket = self.take()["ticket"]
        self.assertTrue(self.store.guard(ticket, "send"))
        self.assertTrue(self.store.guard(ticket, "send"))
        self.sql("update private.campus_anchors set prepare_until=now(),expires=now()")
        for action in ("current", "send", "refresh"):
            self.assertFalse(self.store.guard(ticket, action))
        self.assertFalse(self.store.complete(ticket, REPORT))
        self.assertEqual(self.status("photos")["state"], "held")

    def test_photo_status_expires_and_revocation_discards_labels(self):
        self.enable()
        selection = self.inventory("10000")
        self.assertEqual(self.photos(selection)["state"], "queued")
        self.sql("update private.campus_anchors set prepare_until=now()")
        self.assertEqual(self.status("photos")["state"], "held")
        self.assertEqual(self.sql("select photo_sample from private.campus_anchors"), [{"photo_sample": None}])
        self.sql("update public.distilled_records set collected_at=now() where data_type='photo_summary'")
        self.assertEqual(self.photos(selection)["state"], "expired")
        self.assertEqual(self.app.budget(), {"jobs_left": 5, "calls_left": 13})
        replacement = str(uuid4())
        self.sql("""update public.distilled_records set extra=jsonb_set(extra,'{sample}',to_jsonb($1::text))
                    where data_type='photo_summary'""", [replacement])
        self.assertEqual(self.photos(replacement)["state"], "queued")
        self.assertEqual(self.revoke("photos")["state"], "revoked")
        self.assertEqual(self.sql("select photo_sample from private.campus_anchors"), [{"photo_sample": None}])
        self.assertEqual(self.take(), {})

    def full_photo_job(self):
        from test_profile_job import snapshot

        data, photos = snapshot(2)
        photos.files.pop("internal-import.json")
        for name, (version, size) in photos.files.items():
            self.sql("""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                       values('library-photos',private.import_storage_root($1::uuid)||'/'||$2,$1::uuid::text,
                              $3,jsonb_build_object('size',$4::integer))""", [self.app.owner, name, version, size])
        response = self.app.rpc("select state from api.request_campus_anchor_profile($1,$2::jsonb,$3,$4)",
                                [self.app.batch, json.dumps(data["manifest"]),
                                 ["amazon", "chatgpt", "chewy", "photos"], POLICY])
        self.assertEqual(response["state"], "queued")
        full = self.take()["data"]
        self.assertEqual(len(full["manifest"]["photos"]), 2)
        self.assertNotIn("photo_sample", full)
        return full

    def test_photo_answers_transfer_but_never_restrict_global_manifest(self):
        self.enable()
        grant = self.photos(self.inventory("2"), {"images": 1, "counts": {"piano": 1}})  # one of two images finished early
        self.finish()
        self.sql("update private.campus_anchors set prepare_until=now()")
        self.assertEqual(self.answer(grant["run_id"], "chess", "no")["state"], "ready")
        full = self.full_photo_job()
        self.assertEqual([(a["source"], a["answer"]) for a in full["anchors"]], [("photos", "no")])
        self.assertEqual([(c["source"], c["answer"]) for c in full["corrections"]], [("photos", "no")])

    def test_global_approval_clears_unclaimed_photo_sample(self):
        self.enable()
        self.assertEqual(self.photos(self.inventory("2"))["state"], "queued")
        self.assertEqual(self.full_photo_job()["anchors"], [])
        self.assertEqual(self.sql("select state,photo_sample from private.campus_anchors"),
                         [{"state": "complete", "photo_sample": None}])

    def test_source_bound_without_personality_and_rejects_unapproved_rows(self):
        self.enable()
        # This request precedes both the Personality reply and global import grant.
        self.sql("""delete from public.distilled_records where source='chatgpt';
                    delete from public.source_connections where source='chatgpt';
                    delete from storage.objects;
                    insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
                    select user_id,'amazon','personality_v4','other','must not be read','{}',now()
                      from public.source_connections where source='amazon'""")
        self.assertEqual(self.request(policy="campus-profile-us-v1")["state"], "denied")
        for source in ("health", "location", "twitter", "photos", "chatgpt", "user", "unknown"):
            with self.subTest(source=source):
                self.assertEqual(self.request(source)["state"], "denied")
        self.assertEqual(self.request()["state"], "queued")
        self.assertIsNone(self.store.take())
        self.assertIsNone(self.store.pool_take(uuid4()))
        data = self.take()["data"]
        self.assertEqual(set(data), {"kind", "owner", "source", "revision", "records", "import", "pipeline", "corrections"})
        self.assertEqual([row["data_type"] for row in data["records"]], ["purchased_product"])
        self.assertEqual(self.sql("select * from private.personality_jobs"), [])

    def test_wrong_owner_future_and_conflicting_taps_cannot_write_answers(self):
        self.enable()
        run = self.request()["run_id"]
        self.finish()
        other = str(uuid4())
        self.assertEqual(self.request(owner=other)["state"], "denied")
        self.assertEqual(self.status(owner=other), {"state": "unavailable"})
        self.assertEqual(self.answer(run, "chess", "yes", owner=other)["state"], "denied")
        for key, answer in (("opera", "yes"), ("unknown", "no"), ("chess", "free text")):
            self.assertEqual(self.answer(run, key, answer)["state"], "denied")
        self.assertEqual(self.answer(run, "chess", "no")["id"], "running")
        self.assertEqual(self.answer(run, "chess", "no"), self.status())
        self.assertEqual(self.answer(run, "chess", "yes")["state"], "denied")
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.answer(run, "running", "yes")["state"], "denied")
        self.assertEqual(len(self.take()["data"]["anchors"]), 1)

    def test_pause_lease_failure_and_revocation_prevent_further_sends(self):
        self.enable()
        self.request()
        self.request("chewy")
        t = self.take()["ticket"]
        self.assertEqual(self.store.pool_take(self.event), {})  # obey launch pacing
        self.assertTrue(self.store.guard(t, "refresh"))
        self.assertTrue(self.store.guard(t, "send"))
        self.sql("update private.campus_spend_lane set enabled=false")
        self.assertFalse(self.store.guard(t, "send"))
        self.sql("update private.campus_spend_lane set enabled=true")
        self.sql("update private.campus_anchors set expires=now() where state='running'")
        self.assertFalse(self.store.guard(t, "refresh"))
        next_t = self.take()["ticket"]
        self.assertEqual(self.status()["state"], "held")
        self.assertEqual(self.revoke("chewy"), {"state": "revoked"})
        self.assertFalse(self.store.guard(next_t, "send"))
        self.assertFalse(self.store.complete(next_t, REPORT))
        self.assertEqual(self.request("chewy")["state"], "revoked")
        self.assertEqual(self.take(), {})

    def test_changed_source_excluded_and_disconnection_erases_answers(self):
        self.enable()
        run = self.request()["run_id"]
        self.finish()
        self.answer(run, "chess", "yes")
        self.sql("update public.distilled_records set name='Changed product' where source='amazon'")
        self.assertEqual(self.status(), {"state": "expired"})
        self.assertEqual(self.answer(run, "opera", "yes"), {"state": "expired"})
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.take()["data"]["anchors"], [])
        self.sql("delete from public.source_connections where source='amazon'")
        self.assertEqual(self.sql("select * from private.campus_anchors"), [])

    def test_bad_tree_is_not_exposed_and_no_eligible_card_is_success(self):
        self.enable()
        self.request()
        t = self.take()["ticket"]
        self.assertFalse(self.store.complete(t, REPORT))
        self.assertTrue(self.store.guard(t, "send"))
        self.assertTrue(self.store.guard(t, "send"))
        for bad in (node("unknown"), node("chess", yes=node("chess")), {"id": "chess"}):
            self.assertFalse(self.store.complete(t, dict(REPORT, tree=bad)))
        self.assertEqual(self.status()["state"], "running")
        self.assertTrue(self.store.complete(t, {"questions": [], "tree": None}))
        self.assertEqual(self.status()["state"], "complete")
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.take()["data"]["anchors"], [])

    def test_spend_caps_and_global_extra_call_roll_back_together(self):
        self.enable()
        self.sql("update private.campus_spend_month set per_student=50")
        self.assertEqual(self.request()["state"], "unavailable")
        self.assertEqual(self.app.budget(), {"jobs_left": 6, "calls_left": 15})
        self.sql("update private.campus_spend_month set per_student=200")
        run = self.request()["run_id"]
        with self.assertRaisesRegex(RuntimeError, "attempt still active"):
            self.sql("select private.spend_settle(id,0,gen_random_uuid()) from private.campus_spend_ledger")
        self.finish()
        self.answer(run, "chess", "yes")
        self.assertEqual(self.profile(), "unavailable")  # 2 + 3 units cannot fit inside 4
        self.assertEqual(self.app.budget(), {"jobs_left": 5, "calls_left": 13})
        self.assertEqual(self.status()["id"], "opera")  # global rollback restored the partial deck
        self.sql("update private.campus_spend_month set per_student=250")
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.app.counters()["reserved_calls"], 3)
        self.assertEqual(self.sql("select sum(units)::int as units from private.campus_spend_ledger"), [{"units": 5}])

    def test_explicit_global_without_source_work_and_pause(self):
        self.enable()
        self.assertEqual(self.profile("campus-profile-us-v1"), "denied")
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.app.counters()["reserved_calls"], 3)
        self.assertEqual(self.sql("select anchor_request from private.campus_profile_routes"), [{"anchor_request": None}])
        job = self.take()
        self.assertEqual(job["data"]["anchors"], [])
        self.assertTrue(self.store.guard(job["ticket"], "send"))
        self.sql("update private.campus_profile_routes set anchors_enabled=false")
        self.assertFalse(self.store.guard(job["ticket"], "send"))

    def test_old_global_client_does_not_transfer_source_consent(self):
        self.enable()
        run = self.request()["run_id"]
        self.finish()
        self.answer(run, "chess", "yes")
        self.assertEqual(self.app.request(), "queued")
        self.assertNotIn("anchors", self.take()["data"])
        self.assertEqual(self.app.counters()["reserved_calls"], 2)
        self.assertEqual(self.profile(), "denied")

    def test_global_stops_running_and_queued_sources(self):
        self.enable()
        self.request()
        self.request("chewy")
        t = self.take()["ticket"]
        self.assertTrue(self.store.guard(t, "send"))
        self.assertEqual(self.profile(), "queued")
        self.assertEqual(self.status()["state"], "complete")
        self.assertEqual(self.status("chewy")["state"], "complete")
        self.assertFalse(self.store.guard(t, "send"))
        self.assertFalse(self.store.complete(t, REPORT))
        self.assertEqual(self.take()["data"]["anchors"], [])
        self.assertEqual(self.take(), {})

    def test_multiple_sources_have_independent_review_and_one_global_cutoff(self):
        self.enable()
        first = self.request()["run_id"]
        second = self.request("chewy")["run_id"]
        self.finish()
        self.finish({"questions": [{"id": "pets", "question": "Do you have a dog?"}], "tree": node("pets")})
        self.answer(first, "chess", "favourite")
        self.answer(second, "pets", "no")
        self.assertEqual(self.profile(), "queued")
        anchors = self.take()["data"]["anchors"]
        self.assertEqual([(a["source"], a["id"], a["answer"]) for a in anchors],
                         [("amazon", "chess", "favourite"), ("chewy", "pets", "no")])
        self.assertNotEqual(anchors[0]["revision"], anchors[1]["revision"])
        self.assertEqual(self.answer(first, "opera", "yes")["state"], "denied")

    def test_source_edit_stops_send_and_event_retirement_erases_decks(self):
        self.enable()
        self.request()
        self.request("chewy")
        t = self.take()["ticket"]
        self.assertTrue(self.store.guard(t, "send"))
        self.sql("update public.distilled_records set removed_at=now() where source='amazon'")
        self.assertFalse(self.store.guard(t, "send"))
        self.assertFalse(self.store.complete(t, REPORT))
        self.finish()
        self.assertEqual(self.status("chewy")["state"], "ready")
        self.sql("delete from private.campus_profile_pool")
        self.assertEqual(self.sql("select * from private.campus_anchors"), [])
        self.assertEqual(self.profile(), "unavailable")
        self.assertIsNone(self.store.pool_take(self.event))

    def test_repeat_across_sources_follows_skip_without_copying_or_cascading(self):
        self.enable()
        first = self.request()["run_id"]
        second = self.request("chewy")["run_id"]
        self.finish()
        self.finish()
        self.assertEqual(self.status("chewy")["id"], "chess")
        # A no would ordinarily lead to running. Another source only follows
        # the skip branch, and cannot submit the stale chess card in parallel.
        self.answer(first, "chess", "no")
        self.assertEqual(self.status("chewy")["id"], "opera")
        self.assertEqual(self.answer(second, "chess", "favourite")["state"], "denied")
        self.assertEqual(self.answer(second, "opera", "yes")["id"], "running")
        self.assertEqual(self.answer(first, "running", "skip")["state"], "complete")
        self.assertEqual(self.status("chewy")["state"], "complete")
        self.assertEqual(self.revoke()["state"], "revoked")
        self.assertEqual(self.status("chewy")["state"], "complete")
        self.assertEqual(self.profile(), "queued")
        self.assertEqual([(a["source"], a["id"], a["answer"]) for a in self.take()["data"]["anchors"]],
                         [("chewy", "opera", "yes")])

    def test_muse_reply_has_one_scoped_connection_and_retractable_corrections(self):
        from unittest.mock import Mock
        import bedrock_provider
        import profile_replay
        import profile_worker
        import sol_wire
        from test_fixture import MIGRATIONS

        # Recreate the installed 0544 + campus state, then exercise the additive upgrade.
        old = Path(__file__).with_name("anchors.sql").read_text().split(
            "create function private.anchor_global_response()", 1)[1].split("create trigger anchor_global_response", 1)[0]
        self.sql("create or replace function private.anchor_global_response()" +
                 old.replace("('claude','gemini','muse')", "('claude','gemini')"))
        args = [self.app.owner, self.app.batch]
        lookup = "select * from private.active_personality_reply($1,$2)"

        def use(provider):
            self.sql("""update public.distilled_records set extra=jsonb_set(extra,'{provider}',to_jsonb($1::text))
                         where source='chatgpt' and data_type='personality_v4'""", [provider])

        use("muse")
        self.assertFalse(self.sql(lookup, args))
        migration = next(MIGRATIONS.glob("0551_*.sql")).read_text()
        self.sql(migration)
        self.sql(migration)
        use("unknown")
        self.assertFalse(self.sql(lookup, args))
        for provider in ("chatgpt", "claude", "gemini", "muse"):
            use(provider)
            self.assertEqual(self.sql(lookup, args), [{"fingerprint": None}])
        self.assertFalse(self.sql(lookup, [str(uuid4()), self.app.batch]))
        self.assertFalse(self.sql(lookup, [self.app.owner, str(uuid4())]))
        self.enable()
        self.enable_swipes()
        self.assertEqual(self.profile(), "queued")

        def send(body):
            req = json.loads(body)
            text = req["input"][0]["content"][0]["text"]
            packet = json.loads(text.partition(sol_wire.MARKER)[2])
            events = [r[0] for r in packet["evidence"] if r[1:3] == ["muse", "did"]]
            self.assertEqual(len(events), 2)
            result = profile_replay.send(body)
            if req["text"]["format"]["name"] == "anchors":
                content = result["output"][0]["content"][0]
                wire = json.loads(content["text"])
                wire["terms"][0]["c"][0]["r"].append(["context", events[0]])
                content["text"] = json.dumps(wire)
            return result

        outcome = profile_worker.run_once(
            self.store, Mock(return_value=self.app.archive), check=lambda **kw: None, take=self.take,
            provider_factory=lambda verify: bedrock_provider.BedrockProvider(verify=verify, send=send))
        self.assertEqual(outcome["questions"], 1)
        self.assertTrue(self.sql(lookup, args)[0]["fingerprint"])
        self.assertTrue(self.swipe("no"))
        correction, = self.corrections()
        scope, = self.sql("select scope from private.campus_corrections where source='global'")
        self.assertIn("chatgpt", scope["scope"])
        self.assertNotIn("muse", scope["scope"])
        self.assertTrue(self.retract(correction["id"]))
        self.assertEqual(self.corrections(), [])

    def test_global_sealed_swipe_lookup_retraction_and_edit(self):
        from unittest.mock import Mock
        import bedrock_provider
        import profile_replay
        import profile_worker
        self.enable()
        self.enable_swipes()
        self.assertEqual(self.profile(), "queued")
        outcome = profile_worker.run_once(
            self.store, Mock(return_value=self.app.archive), check=lambda **kw: None, take=self.take,
            provider_factory=lambda verify: bedrock_provider.BedrockProvider(verify=verify, send=profile_replay.send))
        self.assertEqual(outcome["questions"], 1)
        self.assertTrue(self.swipe("no"))
        self.assertTrue(self.swipe("no"))
        correction, = self.corrections()
        self.assertEqual(correction["source"], "global")
        self.assertIn("chess", correction["question"])
        self.assertEqual(self.corrections(str(uuid4())), [])
        def payload():
            return self.sql("select private.campus_profile_payload(r) as p from private.campus_profile_runs r")[0]["p"]

        evidence, = payload()["global_corrections"]
        self.assertEqual(evidence[0], self.app.batch)
        self.assertEqual(evidence[2], correction["question"])
        self.assertEqual(evidence[3]["question_id"], evidence[1])
        # The sealed No stays historical, while an owner edit changes its
        # effective status in both the list and subsequent model inputs.
        edit = """insert into private.personality_claim_edits
                    (user_id,edit_id,import_id,claim_id,operation,value,request_sha256,original_import_id,
                     question_id,receipt,kind,label,evidence_ids)
                    select user_id,gen_random_uuid(),import_id,question_id,$1,'','test',import_id,
                           question_id,provenance->>'receipt','activity',question,'{}'
                      from private.personality_response_history"""
        self.sql(edit, ["yes"])
        self.assertEqual(self.corrections(), [])
        self.assertEqual(payload()["global_corrections"], [])
        self.sql(edit, ["reset"])
        self.assertEqual(self.corrections(), [correction])
        self.assertTrue(self.retract(correction["id"]))
        self.assertEqual(self.corrections(), [])
        self.assertEqual(payload()["global_corrections"], [])
        self.assertEqual(self.sql("select response from private.personality_response_history"), [{"response": "no"}])

    def test_source_false_survives_event_is_private_and_pins_later_source(self):
        self.enable()
        run = self.request()["run_id"]
        cards = [dict(q, proposition="d"*64) for q in REPORT["questions"]]
        old = self.finish(dict(REPORT, questions=cards))
        self.answer(run, "chess", "no")
        self.answer(run, "chess", "no")
        entry, = self.corrections()
        self.assertEqual(entry["question"], "Do you enjoy chess?")
        self.assertEqual(self.sql("select truth,proposition,run_id,revision from private.campus_corrections"),
                         [dict(truth=False, proposition="d"*64, run_id=run, revision=old["revision"])])
        other = str(uuid4())
        self.assertEqual(self.corrections(other), [])
        self.assertTrue(self.retract(entry["id"], owner=other))
        self.sql("delete from private.campus_profile_pool")
        self.assertEqual(self.corrections(), [entry])
        self.event = uuid4()
        self.event_ready()
        self.request("chewy")
        self.assertEqual(self.finish()["corrections"], [])
        self.assertEqual(self.status("chewy")["id"], "opera")  # duplicate skipped across events
        self.sql("update public.distilled_records set name='Changed product' where source='amazon'")
        self.request()
        next_job = self.take()
        self.assertNotEqual(next_job["data"]["revision"], old["revision"])
        self.assertEqual(next_job["data"]["corrections"], [dict(
            id="chess", source="amazon", question=entry["question"], revision=old["revision"],
            answer="no", proposition="d"*64)])
        self.assertTrue(self.store.guard(next_job["ticket"], "send"))
        self.assertTrue(self.retract(entry["id"]))
        self.assertTrue(self.retract(entry["id"]))
        self.assertFalse(self.store.guard(next_job["ticket"], "send"))
        self.assertEqual(self.corrections(), [])

    def test_retract_removes_current_answer_and_prevents_global_reuse(self):
        self.enable()
        run = self.request()["run_id"]
        self.finish()
        self.answer(run, "chess", "no")
        entry, = self.corrections()
        self.assertTrue(self.retract(entry["id"]))
        self.assertEqual(self.profile(), "queued")
        data = self.take()["data"]
        self.assertEqual(data["anchors"], [])
        self.assertEqual(data["corrections"], [])
        self.assertEqual(data["global_corrections"], [])

    def test_durable_false_global_handoff_without_source_clicks_and_disconnect_cleanup(self):
        self.enable()
        run = self.request()["run_id"]
        self.finish()
        self.answer(run, "chess", "no")
        self.sql("delete from private.campus_profile_pool")
        self.event = uuid4()
        self.event_ready()
        self.assertEqual(self.profile(), "queued")
        job = self.take()
        self.assertEqual(job["data"]["anchors"], [])
        self.assertEqual(job["data"]["corrections"][0]["answer"], "no")
        self.assertTrue(self.store.guard(job["ticket"], "send"))
        self.sql("delete from public.source_connections where source='amazon'")
        self.assertFalse(self.store.guard(job["ticket"], "send"))
        self.assertEqual(self.corrections(), [])

    def test_explicit_stop_clears_source_false_while_skip_and_yes_never_add(self):
        self.enable()
        run = self.request()["run_id"]
        self.finish()
        self.answer(run, "chess", "skip")
        self.answer(run, "opera", "favourite")
        self.assertEqual(self.corrections(), [])
        self.answer(run, "running", "no")
        self.assertEqual(len(self.corrections()), 1)
        self.revoke()
        self.assertEqual(self.corrections(), [])
        self.assertEqual(self.sql("select answers from private.campus_anchors"), [{"answers": []}])

    def test_cancel_later_run_preserves_prior_source_corrections(self):
        self.enable()
        run = self.request()["run_id"]
        self.finish()
        self.answer(run, "chess", "no")
        prior = self.corrections()
        self.sql("update public.distilled_records set name='Another product' where source='amazon'")
        next_run = self.request()["run_id"]
        self.assertNotEqual(run, next_run)
        self.finish()
        self.assertEqual(self.status()["id"], "opera")
        self.answer(next_run, "opera", "no")
        self.assertEqual(len(self.corrections()), 2)
        self.revoke()
        self.assertEqual(self.corrections(), prior)


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == "campus-us-sol61",
            "requires disposable local campus database")
class PersonalityAnchorSQL(TestCase):
    policy = "campus-personality-anchors-nova-us-v1"

    def setUp(self):
        from test_fixture import MIGRATIONS
        from test_nova_rehearsal import NovaUpgrade

        self.db = db = NovaUpgrade()
        self.addCleanup(db.doCleanups)
        db.setUp()
        db.upgrade()
        db.sql(next(MIGRATIONS.glob("0551_*.sql")).read_text())
        for name in ("anchor_answer_scope", "nova_personality_anchors"):
            db.sql(Path(__file__).with_name(name + ".sql").read_text())

    def invoke(self, action="request", provider="chatgpt", *, owner=None, batch=None, policy=None):
        return self.db.app.rpc("select api.campus_personality_anchors($1,$2,$3,$4) as a",
            [action, batch or self.db.app.batch, provider, policy or self.policy], owner=owner)["a"]

    def test_admission_is_bound_to_the_current_tap_and_explicit_96_route(self):
        db = self.db
        budget = db.app.budget()
        self.assertEqual(db.anchor("chatgpt"), "denied")
        for kwargs in (dict(batch=str(uuid4())), dict(provider="muse"), dict(owner=str(uuid4())),
                       dict(policy="campus-anchors-nova-us-v1"), dict(action="join")):
            self.assertEqual(self.invoke(**kwargs)["state"], "denied")
        self.assertEqual(self.invoke("status")["state"], "unavailable")
        db.sql("update private.campus_profile_routes set rehearsal_policy='campus-nova-rehearsal-95-v1',"
               "rehearsal_96_joined_at=null")
        self.assertEqual(self.invoke()["state"], "denied")
        self.assertEqual(db.app.budget(), budget)
        self.assertFalse(db.sql("select 1 from private.campus_anchors"))

    def test_all_providers_get_only_the_current_reply_then_one_global_handoff(self):
        from written_ontology.normalize import stable_hash
        from written_ontology.question_concepts import proposition, question_id

        db = self.db
        text = "Does the club in your reply meet outside class?"
        card = dict(id=question_id(text), question=text,
                    proposition=stable_hash("source-context-v1", *proposition(text)))
        for provider, vote in zip(("chatgpt", "claude", "gemini", "muse"), ("yes", "no", "skip", "favourite")):
            with self.subTest(provider=provider):
                db.sql("begin")
                try:
                    db.sql("update public.distilled_records set extra=jsonb_set(extra,'{provider}',to_jsonb($1::text)) "
                           "where source='chatgpt' and data_type='personality_v4'", [provider])
                    request = self.invoke(provider=provider)
                    self.assertEqual(request["state"], "queued")
                    self.assertEqual(self.invoke(provider=provider), request)
                    self.assertEqual(db.app.budget(), {"jobs_left": 5, "calls_left": 13})
                    job = db.take()
                    data, ticket = job["data"], job["ticket"]
                    self.assertEqual(data["personality_policy"], self.policy)
                    self.assertEqual(data["personality_import"], str(db.app.batch))
                    self.assertEqual(data["personality_provider"], provider)
                    self.assertEqual(data["import"], request["run_id"])
                    self.assertFalse({"marker", "connection", "files", "pages", "photo_sample"} & data.keys())
                    row, = data["records"]
                    self.assertEqual((row["source"], row["data_type"], row["item_id"]),
                                     ("chatgpt", "personality_v4", "current"))
                    self.assertTrue(db.guard(ticket, "send"))
                    self.assertTrue(db.guard(ticket, "send"))
                    self.assertFalse(db.guard(ticket, "send"))
                    self.assertTrue(db.app.store.complete(ticket, dict(questions=[card], tree=node(card["id"]))))
                    self.assertEqual(self.invoke("status", provider)["question"], text)
                    self.assertEqual(db.app.rpc("select api.answer_campus_anchor($1,$2,$3) as a",
                        [request["run_id"], card["id"], vote])["a"]["state"], "complete")
                    self.assertEqual(db.request(), "queued")
                    db.sql("update private.campus_profile_pool set next_start=null")
                    global_data = db.take()["data"]
                    expected = dict(card, source="chatgpt", revision=data["revision"], answer=vote)
                    self.assertEqual(global_data["anchors"], [expected])
                    self.assertEqual(global_data["corrections"], [expected] if vote == "no" else [])
                finally:
                    db.sql("rollback")

    def test_change_marker_or_reply_withdrawal_or_stop_invalidates_pending_ticket(self):
        db = self.db
        self.assertEqual(self.invoke()["state"], "queued")
        ticket = db.take()["ticket"]
        self.assertTrue(db.guard(ticket, "current"))
        for statement in (
            "update storage.objects set version='changed'",
            "delete from storage.objects",
            "update public.distilled_records set detail='Changed' where source='chatgpt'",
            "update public.distilled_records set extra=extra||'{\"provider\":\"muse\"}'::jsonb where source='chatgpt'",
            "delete from public.source_connections where source='chatgpt'",
        ):
            db.sql("begin")
            try:
                db.sql(statement)
                self.assertFalse(db.guard(ticket, "send"))
            finally:
                db.sql("rollback")
        self.assertEqual(self.invoke("stop", "muse")["state"], "denied")
        self.assertTrue(db.guard(ticket, "current"))
        self.assertEqual(self.invoke("stop")["state"], "revoked")
        self.assertFalse(db.guard(ticket, "send"))
