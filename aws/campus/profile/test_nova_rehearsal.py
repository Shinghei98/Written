"""Run the upgrade against a disposable full pre-Nova college backend."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import UUID, uuid4

ROOT = Path(__file__).parent
NOVA = "campus-us-nova-pro"
POLICY = "campus-nova-rehearsal-95-v1"
FULL = "campus-nova-rehearsal-96-v1"
ADDED = ["health", "location", "twitter"]
SOURCES = ["amazon", "chatgpt", "chewy"]


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == "campus-us-sol61",
            "start with US Sol in disposable PGlite")
class NovaUpgrade(TestCase):
    def setUp(self):
        from aws.campus.budget import test_budget as budget
        base = budget.Spending()
        self.addCleanup(base.doCleanups)
        base.setUp()
        self.app, self.sql, self.event = base.app, base.sql, str(uuid4())
        for name in ("warm_pool", "warm_dispatch", "anchors", "nova_rehearsal"):
            self.sql((ROOT / (name + ".sql")).read_text())
        self.app.pipeline = NOVA
        self.base = base

    def join(self, consent=POLICY, build=95):
        return self.app.rpc("select api.join_campus_rehearsal($1,$2) as reply",
                            [consent, build])["reply"]["state"]

    def warm(self):
        self.assertEqual(self.join(), "unavailable")
        self.base.ready()
        self.sql("delete from private.campus_profile_routes")
        self.sql("""insert into private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,
                    max_active,launches_left,paused,starts_per_minute,last_ready,last_launch)
                    values($1,now()-interval '10 minutes',now()-interval '1 minute',
                           now()+interval '45 minutes',2,4,false,8,now(),now())""", [self.event])
        self.sql("""update private.campus_profile_dispatch set remaining=10,last_tick=now();
                    update private.campus_profile_budget set jobs_left=6,calls_left=15;
                    insert into private.campus_nova_rehearsal(event_id,starts,ends,enabled)
                    select event_id,now(),closes_at,true from private.campus_profile_pool""")
        self.assertEqual(self.join(), "unavailable")
        self.app.role("anon", "select public.written_profile_pool_dispatch($1,$2,0,2)",
                      self.app.token, self.event)
        self.assertEqual(self.app.role("written_profile_worker",
            "select private.campus_profile_pool_take($1) as payload", self.event)[0]["payload"], {})

    def test_closed_then_live_and_expired(self):
        self.warm()
        self.assertEqual(self.join(build=94), "unavailable")
        self.assertEqual(self.join(consent="campus-anchors-us-v1"), "unavailable")
        self.assertEqual(self.join(), "active")
        self.assertEqual(self.join(), "active")
        self.assertEqual(self.app.status(), "absent")
        self.assertEqual(self.base.balances(), {})
        self.assertEqual(self.app.request(), "denied")
        self.assertEqual(self.app.rpc("select state from api.request_campus_anchor_profile($1,$2,$3,$4)",
            [self.app.batch, None, ["amazon","chatgpt","chewy"],"campus-anchors-nova-us-v1"])["state"], "queued")
        self.assertEqual(self.app.counters()["reserved_calls"], 3)
        job = self.app.role("written_profile_worker", "select private.campus_profile_pool_take($1) as payload",
                            self.event)
        self.assertEqual(job[0]["payload"]["data"]["pipeline"], NOVA)
        self.sql("update private.campus_nova_rehearsal set enabled=false")
        self.assertEqual(self.join(), "unavailable")

    def install(self):
        self.sql((ROOT / "nova_rehearsal_scope.sql").read_text())
        self.sql((ROOT / "nova_anchor_batches.sql").read_text())

    def status(self, consent=FULL, build=96):
        return self.app.rpc("select api.campus_rehearsal_status($1,$2) as reply",
                            [consent, build])["reply"]

    def upgrade(self):
        self.warm()
        self.assertEqual(self.join(FULL, 96), "unavailable")
        self.install()
        for policy, build in ((None, 96), (FULL, None), (POLICY, 96), (FULL, 95), (FULL, 97)):
            self.assertEqual(self.join(policy, build), "unavailable")
            self.assertEqual(self.status(policy, build), {"state": "unavailable"})
        self.assertEqual(self.status(), {"state": "needs_consent"})
        self.assertEqual(self.join(FULL, 96), "active")
        self.assertEqual(self.join(), "unavailable")
        self.assertEqual(self.status(), {"state": "active"})

    def connect(self, *sources):
        self.sql("""insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                  select $1,s,1,now() from unnest($2::text[]) as x(s)""", [self.app.owner, list(sources)])

    def request(self, sources=SOURCES, manifest=None, owner=None):
        return self.app.rpc("select state from api.request_campus_anchor_profile($1,$2::jsonb,$3,$4)",
            [self.app.batch, json.dumps(manifest) if manifest else None, sources, "campus-anchors-nova-us-v1"],
            owner=owner)["state"]

    def take(self):
        return self.app.role("written_profile_worker",
            "select private.campus_profile_pool_take($1) as payload", self.event)[0]["payload"]

    def guard(self, ticket, action):
        return self.app.role("written_profile_worker",
            "select private.campus_profile_guard($1,$2) as ok", ticket, action)[0]["ok"]

    def anchor(self, source, owner=None):
        return self.app.rpc("select api.request_campus_anchors($1,$2) as reply",
                            [source, "campus-anchors-nova-us-v1"], owner=owner)["reply"]["state"]

    def anchor_status(self, source):
        return self.app.rpc("select api.campus_anchors_status($1) as reply", [source])["reply"]["state"]

    def route(self):
        return self.sql("select * from private.campus_profile_routes where user_id=$1", [self.app.owner])[0]

    def current_archive(self):
        self.sql("""delete from private.x_replay_config;
                    insert into private.x_replay_config(id,enabled,compliance_url)
                    values(true,true,'https://example.invalid/compliance')""")
        self.sql("""insert into public.x_replay_archives(user_id,run_id,captured_at,report)
                  select user_id,gen_random_uuid(),last_distilled_at,'{}'
                  from public.source_connections where user_id=$1 and source='twitter'""", [self.app.owner])
        self.sql("""insert into public.x_replay_archive_pages(user_id,run_id,endpoint,page_number,item_count,raw_body)
                  select user_id,run_id,'likes',1,1,'{"data":[{"text":"Synthetic origami"}]}'
                  from public.x_replay_archives where user_id=$1""", [self.app.owner])

    def test_rejoin_requires_explicit_96_disclosure_and_preserves_quotas(self):
        self.warm()
        self.assertEqual(self.join(), "active")
        self.sql("update private.campus_profile_routes set anchor_jobs_left=7")
        before = self.route()
        self.install()
        self.assertEqual(self.join(), "active")
        self.assertEqual(self.status(), {"state": "needs_consent"})
        self.connect(*ADDED)
        for extra in ADDED:
            self.assertEqual(self.anchor(extra), "denied")
        self.assertEqual(self.request(), "denied")
        self.assertEqual(self.request(SOURCES + ADDED), "denied")
        self.assertEqual(self.join(POLICY, 96), "unavailable")
        self.assertEqual(self.join(FULL, 95), "unavailable")
        self.assertEqual(self.route(), dict(before, rehearsal_96_joined_at=None))
        saved = self.app.budget()
        self.assertEqual(self.join(FULL, 96), "active")
        route = self.route()
        self.assertEqual(route["rehearsal_policy"], FULL)
        self.assertIsNotNone(route["rehearsal_96_joined_at"])
        self.assertEqual(sorted(before["allowed_sources"] + ADDED), route["allowed_sources"])
        for key in ("expires_at", "anchor_jobs_left", "jobs_left", "rehearsal_joined_at"):
            self.assertEqual(route[key], before[key])
        self.assertEqual(self.join(FULL, 96), "active")
        self.assertEqual(self.join(), "unavailable")
        self.assertEqual(self.route(), route)
        self.assertEqual(self.app.budget(), saved)
        self.assertEqual(self.base.balances(), {})

    def test_never_adopt_manual_route_restore_permissions_or_extend_a_window(self):
        self.warm()
        self.install()
        self.app.route(self.app.owner)
        manual = self.route()
        self.assertEqual(self.join(FULL, 96), "unavailable")
        self.assertEqual(self.route(), manual)
        self.sql("delete from private.campus_profile_routes")
        self.assertEqual(self.join(), "active")
        for change in ["paused=true", "anchors_enabled=false", "expires_at=now()+interval '5 minutes'",
                       "allowed_sources=array_remove(allowed_sources,'amazon')"]:
            self.sql("begin")
            try:
                self.sql("update private.campus_profile_routes set " + change)
                self.assertEqual(self.status()["state"], "unavailable")
                self.assertEqual(self.join(FULL, 96), "unavailable")
            finally:
                self.sql("rollback")
        self.sql("update private.campus_nova_rehearsal set enabled=false")
        self.assertEqual(self.join(FULL, 96), "unavailable")
        self.assertEqual(self.route()["rehearsal_policy"], POLICY)

    def test_unchanged_95_contract_and_inflight_job_not_expanded(self):
        self.warm()
        self.install()
        self.assertEqual(self.join(), "active")
        self.assertEqual(self.request(), "queued")
        self.assertEqual(self.join(FULL, 96), "unavailable")
        job = self.take()
        self.assertNotIn("rehearsal_policy", job["data"])
        self.assertEqual(job["data"]["sources"], SOURCES)
        self.assertTrue(self.guard(job["ticket"], "send"))

    def legacy_result(self, job, calls=1):
        """An already in-flight build 96 result, not a current generation path."""
        import source_question
        import swipe_receipts
        self.assertEqual(job["data"]["rehearsal_policy"], FULL)
        for _ in range(calls):
            self.assertTrue(self.guard(job["ticket"], "send"))
        text = "I chose these items for my own projects."
        question = dict(id=swipe_receipts.question_id(text), question=text,
                        proposition=source_question.context_key(text))
        return dict(questions=[question], fallback=True,
                    tree=dict(id=question["id"], yes=None, no=None, skip=None))

    def test_timeout_never_manufactures_a_question(self):
        import anchor_review
        from bedrock_provider import BedrockError
        self.upgrade()
        for lane in (1, 2):
            self.sql("begin")
            try:
                self.assertEqual(self.anchor("amazon"), "queued")
                job = self.take()
                remaining = lane

                def provider(*args, **kwargs):
                    nonlocal remaining
                    self.assertTrue(self.guard(job["ticket"], "send"))
                    remaining -= 1
                    if remaining:
                        return {"claims": []}
                    raise BedrockError("timeout", ambiguous=True)

                with self.assertRaises(BedrockError):
                    anchor_review.generate_source(job["data"], provider,
                                                  lambda: self.guard(job["ticket"], "current"))
                self.assertEqual(remaining, 0)
                self.assertTrue(self.guard(job["ticket"], "hold"))
                self.assertEqual(self.anchor_status("amazon"), "held")
                self.assertEqual(self.sql("select calls,questions from private.campus_anchors"),
                                 [{"calls": lane, "questions": {}}])
            finally:
                self.sql("rollback")

    def test_legacy_clarification_to_private_anchors_corrections_and_undo(self):
        import anchor_review
        self.upgrade()
        for calls, answer in ((1, "no"), (2, "yes"), (2, "skip"), (1, "favourite")):
            with self.subTest(calls=calls, answer=answer):
                self.sql("begin")
                try:
                    self.assertEqual(self.anchor("amazon"), "queued")
                    job = self.take()
                    result = self.legacy_result(job, calls)
                    card, = result["questions"]
                    self.assertTrue(self.app.store.complete(job["ticket"], result))
                    self.assertEqual(self.app.budget(), {"jobs_left": 5, "calls_left": 13})
                    self.assertEqual(self.sql("select calls from private.campus_anchors"), [{"calls": calls}])
                    status = self.app.rpc("select api.campus_anchors_status($1) as a", ["amazon"])["a"]
                    self.assertEqual(status, dict(state="ready", run_id=job["data"]["import"],
                                                  id=card["id"], question=card["question"]))
                    tap = "select api.answer_campus_anchor($1,$2,$3) as a"
                    args = [status["run_id"], card["id"], answer]
                    other = str(uuid4())
                    self.assertEqual(self.app.rpc(tap, args, owner=other)["a"]["state"], "denied")
                    self.assertEqual(self.app.rpc(tap, args)["a"]["state"], "complete")
                    self.assertEqual(self.request(), "queued")
                    self.sql("update private.campus_profile_pool set next_start=null")
                    profile = self.take()
                    data = profile["data"]
                    self.assertEqual(data["anchors"], [dict(id=card["id"], question=card["question"],
                        answer=answer, source="amazon", revision=job["data"]["revision"])])
                    answers, _, _ = anchor_review._answers(data["anchors"], SOURCES)
                    self.assertEqual([a["answer"] for a in answers], [] if answer == "skip" else [answer])
                    self.assertTrue(self.guard(profile["ticket"], "current"))
                    if answer != "no":
                        self.assertEqual(data["corrections"], [])
                        continue
                    _, vetoes = anchor_review._false_claims(data["corrections"], (), None, SOURCES)
                    self.assertEqual(vetoes, {card["proposition"]})
                    corrections = "select coalesce(jsonb_agg(c),'[]') as a from api.campus_corrections() c"
                    self.assertEqual(self.app.rpc(corrections, [], owner=other)["a"], [])
                    correction, = self.app.rpc(corrections, [])["a"]
                    self.assertEqual(correction["question"], card["question"])
                    self.assertTrue(self.app.rpc("select api.retract_campus_correction($1) as ok",
                                                 [correction["id"]])["ok"])
                    self.assertEqual(self.app.rpc(corrections, [])["a"], [])
                    self.assertEqual(self.sql("select answers from private.campus_anchors"), [{"answers": []}])
                    self.assertFalse(self.guard(profile["ticket"], "send"))
                finally:
                    self.sql("rollback")

    def test_clarification_requires_96_at_grant_and_one_current_guarded_send(self):
        self.warm()
        self.assertEqual(self.join(), "active")
        self.assertEqual(self.anchor("amazon"), "queued")
        self.install()
        self.assertEqual(self.join(FULL, 96), "active")
        older = self.take()
        self.assertNotIn("rehearsal_policy", older["data"])
        self.assertTrue(self.guard(older["ticket"], "send"))
        self.assertEqual(self.anchor("chewy"), "queued")
        self.sql("update private.campus_profile_pool set next_start=null")
        job = self.take()
        ticket = job["ticket"]
        self.sql("begin")
        try:
            result = self.legacy_result(job)
        finally:
            self.sql("rollback")
        self.assertFalse(self.app.store.complete(older["ticket"], result))
        self.assertFalse(self.app.store.complete(ticket, result))
        self.assertTrue(self.guard(ticket, "send"))
        card, = result["questions"]
        for invalid in (dict(questions=[card], tree=result["tree"]), dict(result, fallback="true"),
                        dict(result, questions=[card, card]), dict(result, tree=None),
                        dict(result, tree=dict(result["tree"], yes=result["tree"])),
                        dict(result, questions=[dict(card, proposition=None)]),
                        dict(result, questions=[dict(card, question="unsafe\ntext")])):
            self.assertFalse(self.app.store.complete(ticket, invalid))
        self.sql("update private.campus_anchors set expires=now()-interval '1 second' where ticket=$1", [ticket])
        self.assertFalse(self.app.store.complete(ticket, result))

    def test_reconnect_after_held_95_import_never_retries_or_refunds_old_work(self):
        self.warm()
        self.assertEqual(self.join(), "active")
        self.assertEqual(self.anchor("amazon"), "queued")
        first = self.take()
        self.assertTrue(self.guard(first["ticket"], "send"))
        self.assertTrue(self.guard(first["ticket"], "send"))
        self.assertTrue(self.guard(first["ticket"], "hold"))
        saved = self.app.budget()
        self.install()
        self.assertEqual(self.join(FULL, 96), "active")
        self.assertEqual(self.anchor("amazon"), "held")
        self.assertEqual(self.app.budget(), saved)
        # A new connect-and-analyze upload changes last_distilled_at even if
        # append_source_records sees no change to any of the account's rows.
        self.sql("update public.source_connections set last_distilled_at=now() where source='amazon'")
        self.assertEqual(self.anchor("amazon"), "queued")
        self.sql("update private.campus_profile_pool set next_start=null")
        fresh = self.take()
        self.assertNotEqual(fresh["data"]["revision"], first["data"]["revision"])
        self.assertTrue(self.app.store.complete(fresh["ticket"], self.legacy_result(fresh)))
        self.assertEqual(self.anchor_status("amazon"), "ready")
        self.assertEqual(self.app.budget(), {"jobs_left": 4, "calls_left": 11})

    def test_timed_photo_clarification_cannot_extend_the_original_sample(self):
        self.upgrade()
        self.connect("photos")
        selection = str(uuid4())
        self.sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
              values($1,'photos','photo_summary','library','Photo library',$2::jsonb,now())""",
                 [self.app.owner, json.dumps({"sample": selection, "images": "100"})])
        grant = self.app.rpc("select api.request_campus_photo_anchors($1,$2::jsonb,20000,$3) as a",
            [selection, json.dumps({"images": 1, "counts": {"pottery": 1}}),
             "campus-photo-anchors-nova-us-v1"])["a"]
        self.assertEqual(grant["state"], "queued")
        job = self.take()
        result = self.legacy_result(job)
        self.sql("begin")
        try:
            self.sql("update private.campus_anchors set expires=now(),prepare_until=now()")
            self.assertFalse(self.app.store.complete(job["ticket"], result))
        finally:
            self.sql("rollback")
        self.assertTrue(self.app.store.complete(job["ticket"], result))
        self.assertEqual(self.anchor_status("photos"), "ready")

    def test_all_22_current_connections_required_and_revocation_fenced(self):
        from profile_job import Snapshot
        from test_profile_job import snapshot
        self.upgrade()
        sources = self.route()["allowed_sources"]
        self.assertEqual(len(set(sources)), 22)
        self.assertTrue(set(ADDED).issubset(sources))
        self.connect(*(set(sources) - set(SOURCES)))
        self.current_archive()
        for source, kind in (("health", "workout"), ("location", "place")):
            self.sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
                values($1,$2,$3,'record','synthetic','{}',now())""", [self.app.owner, source, kind])
        data, archive = snapshot(1)
        manifest = data["manifest"]
        photo, = manifest["photos"]
        version, size = archive.files[photo["file"]]
        self.sql("""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                   values('library-photos',private.import_storage_root($1::uuid)||'/'||$2,$1::uuid::text,
                          $3,jsonb_build_object('size',$4::integer))""", [self.app.owner, photo["file"], version, size])
        self.assertEqual(self.request(sources, manifest, owner=str(uuid4())), "denied")
        for missing in sources:
            self.assertEqual(self.request([s for s in sources if s != missing], manifest), "denied")
        self.assertEqual(self.request(SOURCES+["amazon"]), "denied")
        self.assertEqual(self.request(sources), "denied")
        self.assertEqual(self.base.balances(), {})
        self.assertEqual(self.request(sources[::-1], manifest), "queued")
        job = self.take()
        payload = job["data"]
        self.assertEqual(payload["sources"], sources)
        self.assertEqual(payload["rehearsal_policy"], FULL)
        self.assertEqual(sorted(c["source"] for c in payload["links"]), sources)
        self.assertTrue({"location", "health"}.issubset({c["source"] for c in payload["records"]}))
        self.assertEqual(payload["pages"][0]["items"], [{"text": "Synthetic origami"}])
        self.assertEqual(payload["versions"], {photo["file"]: version})
        self.assertEqual(payload["manifest"], manifest)
        with TemporaryDirectory() as scratch:
            view = Snapshot(payload, self.app.archive, Path(scratch))
            self.assertEqual(view.inventory.photo_count, 1)
            self.assertEqual(view.sources, set(sources))
            self.assertEqual(view.pages[0]["items"][0]["text"], "Synthetic origami")
        self.assertEqual(self.app.counters()["reserved_calls"], 4)
        self.assertTrue(self.guard(job["ticket"], "send"))
        self.assertEqual(self.app.revoke(), "revoked")
        self.assertFalse(self.guard(job["ticket"], "send"))

    def test_each_new_source_ticket_contains_only_its_own_projection(self):
        import anchor_review
        from datetime import datetime, timezone
        self.upgrade()
        self.connect(*ADDED)
        self.current_archive()
        self.sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
            values ($1,'health','workout','training','Rowing','{"duration_min":"26","device":"private-device"}',now()),
                   ($1,'health','diagnosis','never','not-an-input','{}',now()),
                   ($1,'location','place','venue','private-address','{"city":"Madison","country":"US"}',now()),
                   ($1,'twitter','place','never','not-an-input','{}',now())""", [self.app.owner])
        for source in ADDED:
            self.assertEqual(self.anchor(source, owner=str(uuid4())), "denied")
            self.assertEqual(self.anchor(source), "queued")
            self.sql("update private.campus_profile_pool set next_start=null")
            job = self.take()
            data = job["data"]
            self.assertEqual(data["rehearsal_policy"], FULL)
            self.assertEqual(data["source"], source)
            self.assertNotIn("connection", data)
            self.assertNotIn("not-an-input", json.dumps(data))
            if source == "twitter":
                self.assertEqual(data["records"], [])
                self.assertEqual(data["last_distilled_at"], data["pages"][0]["captured_at"])
                self.assertEqual(data["record_count"], 1)
                self.assertEqual(data["pages"][0]["items"], [{"text": "Synthetic origami"}])
            else:
                self.assertNotIn("pages", data)
                self.assertEqual([r["source"] for r in data["records"]], [source])
            index = anchor_review._project(data, UUID(self.app.owner), source, datetime.now(timezone.utc).isoformat())
            self.assertTrue(index, source)
            self.assertNotIn("private-device", json.dumps(index))
            self.assertNotIn("private-address", json.dumps(index))
            self.assertTrue(self.guard(job["ticket"], "send"))
            self.assertTrue(self.guard(job["ticket"], "send"))
            self.assertFalse(self.guard(job["ticket"], "send"))
            self.assertTrue(self.app.store.complete(job["ticket"], {"questions": [], "tree": None}))
            self.assertEqual(self.anchor_status(source), "complete")

    def joint_music(self, primary="apple_music", owner=None):
        return self.app.rpc("select api.request_campus_anchors($1,$2) as result",
            [primary, "campus-anchors-nova-us-music-v1"], owner=owner)["result"]["state"]

    def music_rows(self):
        self.sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
            values ($1,'apple_music','library_song','song-1','Cloud Waltz','{}',now()),
                   ($1,'music_library','library_song','song-2','Device Waltz','{"play_count":"3"}',now()),
                   ($1,'music_library','unrelated','ignore','must-not-travel','{}',now())""", [self.app.owner])

    def test_joint_tap_requires_both_grants_and_current_saves(self):
        self.warm()
        self.install()
        self.assertEqual(self.join(), "active")
        self.connect("apple_music")
        self.assertEqual(self.joint_music(), "denied")
        self.assertEqual(self.join(FULL, 96), "active")
        self.assertEqual(self.joint_music(), "denied")
        self.connect("music_library")
        self.music_rows()
        self.assertEqual(self.joint_music(owner=str(uuid4())), "denied")
        self.assertEqual(self.joint_music("amazon"), "denied")
        self.assertEqual(self.joint_music("music_library"), "denied")
        self.sql("begin")
        try:
            self.sql("""update private.campus_profile_routes
                         set allowed_sources=array_remove(allowed_sources,'music_library')""")
            self.assertEqual(self.joint_music(), "denied")
        finally:
            self.sql("rollback")
        for primary in ("apple_music", "music_library"):
            self.sql("begin")
            try:
                # A cloud-only or device-only tap never draws older records
                # from another batch, even when both are on the account.
                self.assertEqual(self.anchor(primary), "queued")
                single = self.take()["data"]
                self.assertNotIn("sources", single)
                self.assertEqual([row["source"] for row in single["records"]], [primary])
            finally:
                self.sql("rollback")
        self.assertEqual(self.joint_music(), "queued")
        self.assertEqual(self.joint_music(), "queued")
        self.assertEqual(self.app.budget(), {"jobs_left": 5, "calls_left": 13})
        job = self.take()
        pair = ["apple_music", "music_library"]
        self.assertEqual(job["data"]["sources"], pair)
        self.assertEqual([row["source"] for row in job["data"]["records"]], pair)
        self.assertNotIn("connections", job["data"])
        self.assertTrue(self.guard(job["ticket"], "current"))
        for source in pair:
            for change in ("update public.distilled_records set name='changed' where source=$1",
                           "update public.source_connections set last_distilled_at=now() where source=$1",
                           "update private.campus_profile_routes set allowed_sources=array_remove(allowed_sources,$1)",
                           "delete from public.source_connections where source=$1"):
                self.sql("begin")
                try:
                    self.sql(change, [source])
                    self.assertFalse(self.guard(job["ticket"], "send"), (source, change))
                    self.assertIn(self.anchor_status("apple_music"), ("expired", "unavailable"))
                finally:
                    self.sql("rollback")

    def test_joint_tap_keeps_play_activity_without_counting_duplicate_holdings(self):
        import anchor_review
        from datetime import datetime, timezone
        self.upgrade()
        self.connect("apple_music", "music_library")
        self.music_rows()
        self.sql("""update public.distilled_records set creator='Choir', name='Waltz',
               extra=extra||'{"album":"Cloud Waltzes"}'::jsonb where data_type='library_song'""")
        for removed in (None, "apple_music", "music_library"):
            with self.subTest(removed=removed):
                self.sql("begin")
                try:
                    if removed:
                        self.sql("delete from public.distilled_records where source=$1", [removed])
                    self.assertEqual(self.joint_music(), "queued")
                    data = self.take()["data"]
                    now = datetime.now(timezone.utc).isoformat()
                    index = anchor_review._project(data, UUID(self.app.owner), "apple_music", now)
                    song, = index.values()
                    if removed != "music_library":
                        self.assertEqual(song["source"], "music_library")
                        self.assertEqual(song["music_activity"]["plays"], 3)
                    else:
                        self.assertEqual(song["source"], "apple_music")
                    if removed:
                        self.assertNotIn("mirror", song)
                    else:
                        self.assertEqual(song["mirror"]["source"], "apple_music")
                finally:
                    self.sql("rollback")

    def test_joint_tap_answer_is_scoped_to_both_libraries(self):
        import anchor_review
        import source_question
        import swipe_receipts
        self.upgrade()
        self.sql((ROOT / "anchor_answer_scope.sql").read_text())
        pair = ["apple_music", "music_library"]
        self.connect(*pair)
        self.music_rows()
        self.assertEqual(self.joint_music(), "queued")
        job = self.take()
        question = "I choose which songs to replay."
        qid = swipe_receipts.question_id(question)
        card = dict(id=qid, question=question, proposition=source_question.context_key(question))
        for _ in range(2):
            self.assertTrue(self.guard(job["ticket"], "send"))
        self.assertTrue(self.app.store.complete(job["ticket"], {
            "questions": [card], "tree": dict(id=qid, yes=None, no=None, skip=None)}))
        self.assertEqual(self.anchor_status("apple_music"), "ready")
        for answer in ("yes", "no"):
            self.sql("begin")
            try:
                state = self.app.rpc("select api.answer_campus_anchor($1,$2,$3) as a",
                                     [job["data"]["import"], qid, answer])["a"]["state"]
                self.assertEqual(state, "complete")
                if answer == "no":
                    self.assertEqual(self.sql("select scope from private.campus_corrections"), [{"scope": pair}])
                    self.assertEqual(self.sql("select private.anchor_source_corrections($1,$2) as v",
                                              [self.app.owner, pair[:1]]), [{"v": []}])
                self.assertEqual(self.request(SOURCES + pair), "queued")
                self.sql("update private.campus_profile_pool set next_start=null")
                profile = self.take()["data"]
                expected = dict(card, answer=answer, revision=job["data"]["revision"],
                                source="apple_music", sources=pair)
                self.assertEqual(profile["anchors"], [expected])
                self.assertEqual(profile["corrections"], [expected] if answer == "no" else [])
                # The cloud side may drop out during screening. A joint
                # answer still applies to the authorized device-side record.
                answers, _, _ = anchor_review._answers(profile["anchors"], {"music_library"})
                self.assertEqual(answers, [dict(question=question, source="music_library",
                                                answer=answer, kind="context")])
                _, vetoes = anchor_review._false_claims(profile["corrections"], (), None, {"music_library"})
                self.assertEqual(vetoes, {card["proposition"]} if answer == "no" else set())
                self.assertEqual(anchor_review._answers(profile["anchors"], {"amazon"})[0], [])
                self.sql("delete from public.source_connections where source='music_library'")
                self.assertEqual(self.sql("select run_id from private.campus_anchors"), [])
                self.assertEqual(self.sql("select id from private.campus_corrections"), [])
            finally:
                self.sql("rollback")

    def test_x_gate_distinguishes_retryable_capture_from_compliance_and_stops_inflight(self):
        self.upgrade()
        self.connect("twitter")
        sources = SOURCES + ["twitter"]
        self.sql("delete from private.x_replay_config")
        for reason in ("x_unavailable", "x_refresh_required"):
            self.assertEqual(self.status(), {"state": "active", "x_state": reason})
            self.assertEqual(self.app.status(), reason)
            self.assertEqual(self.request(sources), reason)
            self.assertEqual(self.anchor("twitter"), reason)
            self.assertEqual(self.anchor_status("twitter"), reason)
            self.assertEqual(self.base.balances(), {})
            if reason == "x_unavailable":
                self.sql("""insert into private.x_replay_config(id,enabled,compliance_url)
                    values(true,true,'https://example.invalid/compliance')""")
        self.current_archive()
        self.assertEqual(self.status(), {"state": "active"})
        self.assertEqual(self.app.status(), "absent")
        self.assertEqual(self.anchor("twitter"), "queued")
        job = self.take()
        self.assertTrue(self.guard(job["ticket"], "send"))
        self.sql("update private.x_replay_config set enabled=false")
        self.assertEqual(self.anchor_status("twitter"), "x_unavailable")
        self.assertFalse(self.guard(job["ticket"], "send"))
        self.sql("update private.x_replay_config set enabled=true")
        self.sql("update public.source_connections set last_distilled_at=now() where source='twitter'")
        self.assertEqual(self.anchor_status("twitter"), "x_refresh_required")
        self.assertFalse(self.guard(job["ticket"], "send"))

    def test_helper_access_and_route_cannot_bypass_consent(self):
        self.upgrade()
        for role in ("authenticated", "anon", "service_role", "written_profile_worker"):
            for call in ("nova96_x_current($1)", "nova96_member($1)", "nova96_access($1)"):
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.app.role(role, "select private." + call, self.app.owner)
            if role != "authenticated":
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    self.app.role(role, "select api.campus_rehearsal_status($1,$2)", FULL, 96)


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == "campus-us-sol61",
            "requires disposable local campus database")
class ContextScope(TestCase):
    """Pass the server's exact context tag through a private tap and a later read."""

    def setUp(self):
        from test_anchor_sql import PersonalityAnchorSQL
        from written_ontology.normalize import stable_hash
        from written_ontology.question_concepts import proposition, question_id

        setup = PersonalityAnchorSQL()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        self.db, self.personality = setup.db, setup.invoke
        self.db.sql((ROOT / "anchor_context_scope.sql").read_text())
        text = "Do you usually make these choices for someone else?"
        self.card = dict(id=question_id(text), question=text,
                         proposition=stable_hash("source-context-v1", *proposition(text)))

    def prepare(self, source=None):
        db = self.db
        if source:
            self.assertEqual(db.anchor(source), "queued")
        db.sql("update private.campus_profile_pool set next_start=null")
        job = db.take()
        for _ in range(2):
            self.assertTrue(db.guard(job["ticket"], "send"))
        return job

    def deliver(self, job, card):
        return self.db.app.store.complete(job["ticket"], {
            "questions": [card], "tree": dict(id=card["id"], yes=None, no=None, skip=None)})

    def answer(self, job, vote):
        return self.db.app.rpc("select api.answer_campus_anchor($1,$2,$3) as a",
                               [job["data"]["import"], self.card["id"], vote])["a"]["state"]

    def test_same_words_in_distinct_apps_keep_both_private_answers_after_global_cutoff(self):
        db = self.db
        for first in ("no", "yes", "favourite", "skip"):
            with self.subTest(first=first):
                db.sql("begin")
                try:
                    expected = []
                    for source, vote in (("amazon", first), ("chewy", "no")):
                        job = self.prepare(source)
                        card = dict(self.card, context=dict(source=source, action="Ordered"))
                        self.assertTrue(self.deliver(job, card))
                        status = db.app.rpc("select api.campus_anchors_status($1) as a", [source])["a"]
                        self.assertEqual(status, dict(state="ready", run_id=job["data"]["import"],
                                                      id=card["id"], question=card["question"]))
                        self.assertEqual(self.answer(job, vote), "complete")
                        self.assertEqual(self.answer(job, vote), "complete")
                        expected.append(dict(card, source=source, revision=job["data"]["revision"], answer=vote))
                    self.assertEqual(db.request(), "queued")
                    db.sql("update private.campus_profile_pool set next_start=null")
                    data = db.take()["data"]
                    self.assertEqual(data["anchors"], expected)
                    self.assertEqual(data["corrections"], [v for v in expected if v["answer"] == "no"])
                    self.assertFalse(db.sql("select 1 from private.campus_anchors where contexts<>'{}'"))
                    public = db.app.rpc("select jsonb_agg(c) as rows from api.campus_corrections() c", [])["rows"]
                    for item in public:
                        self.assertEqual(set(item), {"id", "source", "question", "answered_at"})
                    self.assertEqual(len(public), len(data["corrections"]))
                finally:
                    db.sql("rollback")

    def test_retraction_disconnect_and_current_guard_use_exact_context(self):
        db = self.db
        card = dict(self.card, context=dict(source="amazon", action="Ordered"))
        job = self.prepare("amazon")
        self.assertTrue(self.deliver(job, card))
        self.assertEqual(self.answer(job, "no"), "complete")
        previous = dict(card, source="amazon", revision=job["data"]["revision"], answer="no")
        correction = db.sql("select id from private.campus_corrections")[0]["id"]
        db.sql("begin")
        try:
            db.sql("delete from public.source_connections where source='amazon'")
            self.assertFalse(db.sql("select 1 from private.campus_anchors"))
            self.assertFalse(db.sql("select 1 from private.campus_corrections"))
        finally:
            db.sql("rollback")
        db.sql("begin")
        try:
            db.sql("update public.source_connections set last_distilled_at=now() where source='amazon'")
            retry = self.prepare("amazon")
            self.assertEqual(retry["data"]["corrections"], [previous])
            self.assertTrue(db.app.rpc("select api.retract_campus_correction($1) as ok", [correction])["ok"])
            self.assertFalse(db.guard(retry["ticket"], "current"))
        finally:
            db.sql("rollback")
        self.assertTrue(db.app.rpc("select api.retract_campus_correction($1) as ok", [correction])["ok"])
        self.assertEqual(db.sql("select answers from private.campus_anchors"), [{"answers": []}])
        self.assertEqual(db.app.rpc("select api.revoke_campus_anchors('amazon') as v", [])["v"]["state"], "revoked")
        self.assertEqual(db.sql("select contexts from private.campus_anchors"), [{"contexts": {}}])
        self.assertFalse(db.sql("select 1 from private.campus_corrections"))

    def test_unbound_claim_still_skips_same_claim_in_other_app(self):
        db = self.db
        first, second = self.prepare("amazon"), self.prepare("chewy")
        claim = dict(self.card, proposition="c"*64)
        for job in (first, second):
            self.assertTrue(self.deliver(job, claim))
        self.assertEqual(self.answer(first, "no"), "complete")
        self.assertEqual(db.anchor_status("chewy"), "complete")
        self.assertEqual(self.answer(second, "yes"), "denied")
        self.assertEqual(db.request(), "queued")
        db.sql("update private.campus_profile_pool set next_start=null")
        data = db.take()["data"]
        self.assertEqual(data["corrections"], data["anchors"])
        self.assertEqual(data["anchors"], [dict(claim, source="amazon", answer="no",
                                                revision=first["data"]["revision"])])

    def test_same_source_different_actions_can_have_independent_corrections(self):
        db = self.db
        db.connect("apple_music", "music_library")
        db.music_rows()
        db.sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
            values ($1,'apple_music','library_album','album-1','Songs','{}',now()),
                   ($1,'apple_music','playlist_item','list-1','Song A','{}',now())""", [db.app.owner])
        negatives = []
        for action, vote in (("Library track", "no"), ("Library album", "no"), ("Playlist item", "yes"),
                             ("Library track", None)):
            db.sql("update public.source_connections set last_distilled_at=last_distilled_at+interval '1 second' "
                   "where source='apple_music'")
            job = self.prepare("apple_music")
            self.assertCountEqual(job["data"]["corrections"], negatives)
            card = dict(self.card, context=dict(source="apple_music", action=action))
            self.assertTrue(self.deliver(job, card))
            if vote:
                self.assertEqual(self.answer(job, vote), "complete")
                if vote == "no":
                    negatives.append(dict(card, source="apple_music", revision=job["data"]["revision"], answer=vote))
            else:
                self.assertEqual(db.anchor_status("apple_music"), "complete")
                self.assertEqual(self.answer(job, "yes"), "denied")
        correction = db.sql("select id from private.campus_corrections "
                            "where context_binding->>'action'='Library track'")[0]["id"]
        self.assertTrue(db.app.rpc("select api.retract_campus_correction($1) as ok", [correction])["ok"])
        self.assertEqual(db.sql("select context_binding from private.campus_corrections"),
                         [{"context_binding": negatives[1]["context"]}])

    def test_malformed_or_out_of_grant_tags_fail_closed(self):
        db = self.db
        job = self.prepare("amazon")
        tag = dict(source="amazon", action="Ordered")
        for binding in (None, [], True, {}, "Ordered", dict(tag, source="chewy"), dict(tag, witness=1),
                        dict(tag, source=None), dict(tag, action=""), dict(tag, action=["Ordered"]),
                        dict(tag, action="extra\ntext"), dict(tag, action="A"*97), dict(tag, action="name@host")):
            with self.subTest(binding=binding):
                self.assertFalse(self.deliver(job, dict(self.card, context=binding)))
        self.assertFalse(self.deliver(job, dict(id=self.card["id"], question=self.card["question"], context=tag)))
        self.assertTrue(self.deliver(job, dict(self.card, context=tag)))
        for role in ("authenticated", "anon", "service_role", "written_profile_worker"):
            for table, column in (("campus_anchors", "contexts"), ("campus_corrections", "context_binding")):
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    db.app.role(role, f"select {column} from private.{table}")

    def test_current_personality_provider_and_joint_music_keep_exact_projected_action(self):
        db = self.db
        pair = ["apple_music", "music_library"]
        db.connect(*pair)
        db.music_rows()
        db.sql("update public.distilled_records set extra=extra||'{\"provider\":\"muse\"}'::jsonb "
               "where source='chatgpt' and data_type='personality_v4'")
        self.assertEqual(self.personality(provider="muse")["state"], "queued")
        job = self.prepare()
        self.assertFalse(self.deliver(job, dict(self.card, context=dict(source="chatgpt", action="did"))))
        personal = dict(self.card, context=dict(source="muse", action="did"))
        self.assertTrue(self.deliver(job, personal))
        self.assertEqual(self.answer(job, "no"), "complete")
        self.assertEqual(db.joint_music(), "queued")
        music_job = self.prepare()
        music = dict(self.card, context=dict(source="music_library", action="Library track"))
        self.assertTrue(self.deliver(music_job, music))
        self.assertEqual(self.answer(music_job, "no"), "complete")
        self.assertEqual(db.request(SOURCES + pair), "queued")
        db.sql("update private.campus_profile_pool set next_start=null")
        payload = db.take()["data"]
        self.assertEqual(payload["anchors"], [
            dict(music, source="apple_music", sources=pair, revision=music_job["data"]["revision"], answer="no"),
            dict(personal, source="chatgpt", revision=job["data"]["revision"], answer="no")])
        self.assertEqual(payload["corrections"], payload["anchors"])
