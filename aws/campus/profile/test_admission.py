"""Authenticated app admission through the real US worker in disposable PGlite."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import test_dispatch_sql as clock
import test_profile_contract as contract


POLICY = "campus-profile-us-v1"
SOURCES = ["amazon", "chatgpt", "chewy"]


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == contract.US,
            "use the US worker mode and an offline PGlite distribution")
class AdmissionFixture(contract.ProfileFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ("dispatch.sql", "admission.sql"):
            cls.sql((contract.HERE / name).read_text())

    def setUp(self):
        super().setUp()
        # Retain only the fixture's signed-in inputs. The app must create
        # both the job and its authorization through the ordinary RPC.
        self.sql("delete from private.personality_jobs where user_id=$1", [self.owner])
        self.addCleanup(self.sql, """delete from private.campus_profile_dispatch;
            delete from private.campus_profile_budget; delete from private.campus_profile_routes""")

    def rpc(self, query, args, *, owner=None):
        try:
            self.sql("select set_config('request.jwt.claim.sub',$1,false)", [owner or self.owner])
            self.sql("set role authenticated")
            return self.sql(query, args)[0]
        finally:
            self.sql("reset role")

    def request(self, *, owner=None, batch=None, policy=POLICY, sources=SOURCES, manifest=None):
        return self.rpc("select state from api.request_campus_profile($1,$2::jsonb,$3::text[],$4)",
                        [batch or self.batch, json.dumps(manifest) if manifest else None, sources, policy],
                        owner=owner)["state"]

    def status(self, **kwargs):
        return self.rpc("select state from api.campus_profile_status($1)", [self.batch], **kwargs)["state"]

    def revoke(self, **kwargs):
        return self.rpc("select state from api.revoke_campus_profile($1)", [self.batch], **kwargs)["state"]

    def route(self, owner):
        self.sql("""insert into private.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources)
                  values ($1, now()+interval '1 hour', 1, array['amazon','chatgpt','chewy','photos'])""", [owner])

    def enable(self):
        self.route(self.owner)
        self.sql("""insert into private.campus_profile_budget(closes_at,jobs_left,calls_left,max_photos,max_bytes)
                  values(now()+interval '1 hour',1,3,10,50000)""")
        self.token = clock.configure(self.sql, "private", self.pipeline)
        self.assertFalse(clock.signal(self.sql, self.token))

    def budget(self):
        return self.sql("select jobs_left,calls_left from private.campus_profile_budget")[0]

    def counters(self):
        return self.sql("""select attempts,submitted,reserved_calls from private.campus_profile_consent
                           where user_id=$1 and import_id=$2""", [self.owner,self.batch])[0]


class Admission(AdmissionFixture):
    def test_request_worker_publication_and_readback(self):
        self.enable()
        self.assertEqual(self.status(), "absent")
        self.assertEqual(self.request(sources=SOURCES[::-1]), "queued")
        self.assertEqual(self.request(), "queued")
        self.assertEqual(self.budget(), dict(jobs_left=0, calls_left=1))
        self.assertTrue(clock.signal(self.sql, self.token))
        self.assertEqual(self.process()["status"], "complete")
        self.assertEqual(self.status(), "complete")
        self.assertEqual(self.revoke(), "complete")
        self.assertEqual(self.request(), "complete")
        self.assertEqual(self.counters(), dict(attempts=1, submitted=1, reserved_calls=2))
        self.assertEqual(self.process(), {"status":"idle"})
        self.send.assert_called_once()
        review = self.rpc("select payload from api.personality_claim_review($1)", [self.batch])["payload"]
        self.assertTrue(review["ready"])
        self.assertIn("playing chess", str(review["items"]))
        self.assertEqual(self.sql("select model from private.personality_claims where user_id=$1", [self.owner]),
                         [{"model":"gpt-6.1-sol"}])

    def test_stale_completed_profile_is_held_on_status_request_and_revoke(self):
        self.enable()
        self.assertEqual(self.request(), "queued")
        self.assertEqual(self.process()["status"], "complete")
        self.assertEqual(self.status(), "complete")
        for change in ("""update public.source_connections set record_count=record_count+1
                          where user_id=$1 and source='amazon'""",
                       """update public.distilled_records set removed_at=now()
                          where user_id=$1 and data_type='personality_v4'""",
                       """update public.distilled_records set extra=jsonb_set(extra,'{prediction_sha256}',
                          to_jsonb(repeat('e',64))) where user_id=$1 and data_type='personality_result'""",
                       "delete from private.personality_claim_reports where user_id=$1"):
            with self.subTest(change=change):
                self.sql("begin")
                try:
                    self.sql(change, [self.owner])
                    self.assertEqual(self.status(), "held")
                    self.assertEqual(self.request(), "held")
                    self.assertEqual(self.revoke(), "held")
                    self.assertIsNone(self.store.take())
                finally:
                    self.sql("rollback")
        self.assertEqual(self.status(), "complete")
        self.send.assert_called_once()

    def test_thousand_admissions_charge_each_import_once(self):
        """Serial synthetic owners. This does not measure Fargate throughput or DB concurrency."""
        self.enable()
        try:
            result, = self.sql(f"""
                begin;
                create temporary table cohort as
                    select i,gen_random_uuid() as uid,gen_random_uuid() as batch
                    from generate_series(1,1001) i;
                grant select on cohort to authenticated;
                insert into auth.users(id,email) select uid,uid::text||'@example.invalid' from cohort;
                insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                    select uid,'chatgpt',1,now() from cohort;
                insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                    select 'library-photos',private.import_storage_root(uid)||'/internal-import.json',
                           uid::text,'1',jsonb_build_object('size',128) from cohort;
                insert into public.distilled_records
                    (user_id,source,data_type,item_id,name,creator,detail,extra,collected_at)
                    select uid,d.source,d.data_type,d.item_id,d.name,d.creator,d.detail,
                           jsonb_set(d.extra,'{{import_id}}',to_jsonb(batch)),now()
                      from cohort cross join public.distilled_records d
                     where d.user_id='{self.owner}' and d.source='chatgpt';
                create index fixture_lookup on public.distilled_records(user_id,source,data_type,item_id);
                insert into private.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources)
                    select uid,now()+interval '3 hours',1,array['chatgpt'] from cohort;
                update private.campus_profile_budget set jobs_left=1000,calls_left=2000,
                    closes_at=now()+interval '3 hours';
                update private.campus_profile_dispatch set remaining=1000,enabled_until=now()+interval '3 hours';
                set local role authenticated;
                do $$ declare account record; previous record; reply text; begin
                    for account in select * from cohort order by i loop
                        perform set_config('request.jwt.claim.sub',account.uid::text,true);
                        select state into strict reply from api.request_campus_profile(
                            account.batch,null,array['chatgpt'],'{POLICY}');
                        -- The first 119 requests fill two hours at one start per minute
                        -- plus one spare minute. Confirm backpressure, then use real
                        -- withdrawals to drain that wave without refunding its budget.
                        if account.i>1 and (account.i-1)%119=0 then
                            if reply is distinct from 'unavailable' then raise exception 'queue overflow'; end if;
                            for previous in select * from cohort where i between account.i-119 and account.i-1 loop
                                perform set_config('request.jwt.claim.sub',previous.uid::text,true);
                                select state into strict reply from api.revoke_campus_profile(previous.batch);
                                if reply is distinct from 'revoked' then raise exception 'withdrawal failed'; end if;
                            end loop;
                            perform set_config('request.jwt.claim.sub',account.uid::text,true);
                            select state into strict reply from api.request_campus_profile(
                                account.batch,null,array['chatgpt'],'{POLICY}');
                        end if;
                        if reply is distinct from (case when account.i<=1000 then 'queued' else 'unavailable' end)
                            then raise exception 'admission % returned %',account.i,reply; end if;
                    end loop;
                end $$;
                reset role;
                select jobs_left,calls_left,
                    (select count(*)::int from private.campus_profile_runs where state='queued') as queued,
                    (select count(*)::int from private.campus_profile_consent) as grants
                  from private.campus_profile_budget
            """)
            self.assertEqual(result, dict(jobs_left=0, calls_left=0, queued=48, grants=1000))
        finally:
            self.sql("rollback")

    def test_no_default_access_or_private_table_privileges(self):
        self.assertEqual(self.request(), "denied")
        self.assertEqual(self.status(), "denied")
        self.assertEqual(self.revoke(), "denied")
        self.route(self.owner)
        self.assertEqual(self.request(), "unavailable")
        self.assertIsNone(self.store.take())
        for role in ("anon","authenticated","service_role","written_profile_worker"):
            grants, = self.sql("""select
                has_function_privilege($1,'api.request_campus_profile(uuid,jsonb,text[],text)','execute') request,
                has_function_privilege($1,'api.campus_profile_status(uuid)','execute') as status,
                has_function_privilege($1,'api.revoke_campus_profile(uuid)','execute') as withdraw,
                has_table_privilege($1,'private.campus_profile_budget','select,insert,delete,update') budget,
                has_table_privilege($1,'private.campus_profile_routes','select,insert,delete,update') route,
                has_table_privilege($1,'private.campus_profile_consent','select,insert,delete,update') consent""",
                [role])
            expected = role == "authenticated"
            self.assertEqual(grants, dict(request=expected, status=expected, withdraw=expected,
                                          budget=False, route=False, consent=False))

    def test_student_probe_reads_only_the_invitation(self):
        def probe():
            # This is the same fresh import ID check the iPhone makes before each transfer.
            return self.rpc("select state from api.campus_profile_status($1)", [str(uuid4())])["state"]

        self.assertEqual(probe(), "denied")
        self.enable()
        self.assertEqual(probe(), "absent")
        self.sql("update private.campus_profile_routes set allowed_sources=array['chatgpt']")
        self.assertEqual(probe(), "absent")
        # Invitation and source approval are independent. The fixture has two
        # additional connections and cannot request just a subset to bypass review.
        for sources in (SOURCES, ["chatgpt"], SOURCES + ["health"], SOURCES + ["location"]):
            with self.subTest(sources=sources):
                self.assertEqual(self.request(sources=sources), "denied")
        self.sql("update private.campus_profile_routes set paused=true")
        self.assertEqual(probe(), "denied")
        self.sql("update private.campus_profile_routes set paused=false,expires_at=now()")
        self.assertEqual(probe(), "expired")
        self.assertEqual(self.sql("select 1 from private.campus_profile_consent where user_id=$1",
                                  [self.owner]), [])
        self.assertEqual(self.sql("select 1 from private.personality_jobs where user_id=$1",
                                  [self.owner]), [])
        self.assertEqual(self.budget(), dict(jobs_left=1, calls_left=3))
        self.send.assert_not_called()

    def test_wrong_scope_expired_and_unknown_owners_fail_closed(self):
        self.enable()
        for bad in (dict(batch=str(uuid4())), dict(batch="0"*32),
                    dict(sources=SOURCES[:2]), dict(sources=SOURCES+["photos"]), dict(sources=None),
                    dict(sources=SOURCES+["other"]), dict(sources=SOURCES+["chatgpt"]), dict(sources=[]),
                    dict(sources=SOURCES+[None]), dict(policy="old-policy"), dict(policy=None)):
            with self.subTest(bad=bad):
                self.assertEqual(self.request(**bad), "denied")
        self.sql("update private.campus_profile_routes set paused=true")
        self.assertEqual(self.request(), "denied")
        self.sql("update private.campus_profile_routes set paused=false,expires_at=now()")
        self.assertEqual(self.request(), "expired")
        self.assertEqual(self.budget(), dict(jobs_left=1, calls_left=3))
        self.assertIsNone(self.store.take())

    def test_synthetic_marker_and_legacy_decision_are_ineligible(self):
        self.enable()
        self.sql("""update public.distilled_records set extra=extra||'{"synthetic":true}'::jsonb
                  where user_id=$1 and source='chatgpt'""", [self.owner])
        self.assertEqual(self.request(), "denied")
        self.sql("""update public.distilled_records set extra=extra-'synthetic'
                  where user_id=$1 and source='chatgpt'""", [self.owner])
        self.sql("""insert into storage.objects(bucket_id,name,owner_id,version)
                 values('library-photos',private.import_storage_root($1::uuid)||'/recall-consent.json',
                        $1::uuid::text,'1')""", [self.owner])
        self.assertEqual(self.request(), "denied")
        self.assertIsNone(self.store.take())

    def test_cross_account_cannot_read_approve_or_revoke(self):
        self.enable()
        other = str(uuid4())
        self.sql("insert into auth.users(id,email) values($1,'other@example.invalid')", [other])
        self.route(other)
        self.assertEqual(self.request(), "queued")
        self.assertEqual(self.status(owner=other), "absent")
        self.assertEqual(self.request(owner=other), "denied")
        self.assertEqual(self.revoke(owner=other), "denied")
        self.assertEqual(self.request(sources=SOURCES[:2]), "denied")
        self.assertEqual(self.status(), "queued")
        self.assertEqual(self.process()["status"], "complete")
        self.assertEqual(self.status(owner=other), "absent")
        self.assertEqual(self.rpc("select count(*)::int n from api.personality_claim_review($1)",
                                  [self.batch], owner=other), {"n":0})

    def test_withdraw_before_admission_prevents_delayed_request(self):
        self.enable()
        self.assertEqual(self.revoke(), "revoked")
        self.assertEqual(self.revoke(), "revoked")
        self.assertEqual(self.request(), "revoked")
        self.assertEqual(self.budget(), dict(jobs_left=1, calls_left=3))
        self.assertFalse(clock.signal(self.sql, self.token))

    def test_revocation_invalidates_active_ticket_and_archive(self):
        self.enable()
        self.assertEqual(self.request(), "queued")
        ticket = self.store.take()["ticket"]
        self.assertEqual(self.status(), "running")
        self.assertEqual(self.revoke(), "revoked")
        self.assertEqual(self.status(), "revoked")
        self.assertEqual(self.request(), "revoked")
        for step in ("refresh","send","current"):
            self.assertFalse(self.store.guard(ticket, step))
        self.assertIsNone(self.sql("select public.profile_archive_path($1,'internal-import.json') v", [ticket])[0]["v"])
        self.assertFalse(self.store.complete(ticket, {}))
        self.assertIsNone(self.store.take())
        self.assertEqual(self.budget(), dict(jobs_left=0, calls_left=1))

    def test_revoke_during_provider_call_prevents_publication(self):
        self.enable()
        self.assertEqual(self.request(), "queued")

        def withdraw(body):
            self.assertEqual(self.counters()["submitted"], 1)
            self.assertEqual(self.revoke(), "revoked")
            return contract.campus_profile._fixture(body)

        self.send.side_effect = withdraw
        with self.assertRaises(contract.worker.Withdrawn):
            self.process()
        self.assertEqual(self.status(), "revoked")
        self.assertEqual(self.state(), dict(state="held", calls=1, retired=True, done=False))
        self.assertIsNone(self.store.take())
        self.assertEqual(self.sql("select from private.personality_claims where user_id=$1", [self.owner]), [])

    def test_pre_submission_failure_exhausts_three_attempts_then_holds(self):
        self.enable()
        self.assertEqual(self.request(), "queued")
        self.archive.read.side_effect = OSError("offline fixture")
        for attempt in range(1,4):
            with self.assertRaises(OSError):
                self.process()
            self.assertEqual(self.status(), "queued" if attempt < 3 else "held")
            self.assertEqual(self.counters(), dict(attempts=attempt, submitted=0, reserved_calls=2))
        self.assertIsNone(self.store.take())
        self.assertEqual(self.request(), "held")
        self.send.assert_not_called()

    def test_expired_lease_before_and_after_submission(self):
        self.enable()
        self.assertEqual(self.request(), "queued")
        first = self.store.take()["ticket"]
        self.sql("update private.campus_profile_runs set expires=now() where ticket=$1", [first])
        self.assertTrue(clock.signal(self.sql, self.token))
        self.assertFalse(self.store.guard(first, "send"))
        second = self.store.take()["ticket"]
        self.assertTrue(self.store.guard(second, "send"))
        self.sql("update private.campus_profile_runs set expires=now() where ticket=$1", [second])
        self.assertFalse(clock.signal(self.sql, self.token))
        self.assertEqual(self.status(), "held")
        self.assertEqual(self.counters(), dict(attempts=2, submitted=1, reserved_calls=2))
        self.assertIsNone(self.store.take())

    def test_paused_or_expired_route_stops_current_lease(self):
        self.enable()
        self.assertEqual(self.request(), "queued")
        ticket = self.store.take()["ticket"]
        self.sql("update private.campus_profile_routes set paused=true")
        self.assertFalse(self.store.guard(ticket, "refresh"))
        self.assertFalse(self.store.guard(ticket, "send"))
        self.assertEqual(self.status(), "denied")
        self.sql("update private.campus_profile_routes set paused=false,expires_at=now()")
        self.assertEqual(self.status(), "expired")
        self.assertFalse(self.store.guard(ticket, "send"))

    def test_cold_dispatcher_and_failed_reservation_leave_no_job(self):
        self.enable()
        self.sql("update private.campus_profile_dispatch set last_tick=now()-interval '4 minutes'")
        self.assertEqual(self.request(), "unavailable")
        self.assertFalse(clock.signal(self.sql, self.token))
        self.sql("update private.campus_profile_budget set calls_left=1")
        self.assertEqual(self.request(), "unavailable")
        self.assertEqual(self.budget(), dict(jobs_left=1, calls_left=1))
        self.assertEqual(self.status(), "absent")
        self.assertEqual(self.sql("select from private.personality_jobs where user_id=$1", [self.owner]), [])
        self.assertEqual(self.sql("select jobs_left from private.campus_profile_routes"), [{"jobs_left":1}])

    def test_lost_capacity_after_snapshot_restores_all_owner_data(self):
        # A local trigger simulates a control change after the initial unlocked
        # check. SQL failures here must roll back even a superseded held run.
        self.enable()
        self.sql("""insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                     values ($1,'photos',0,now())""", [self.owner])
        request = dict(sources=SOURCES+["photos"], manifest=dict(
            visibility="visible-only-v1", selection="visible-library-v1", photos=[], count=0))
        for held in (False, True):
            for change in ("delete from private.campus_profile_dispatch",
                           "update private.campus_profile_dispatch set remaining=0",
                           "update private.campus_profile_dispatch set last_tick=null",
                           "delete from private.campus_profile_budget",
                           "update private.campus_profile_budget set jobs_left=0",
                           "update private.campus_profile_budget set seconds_per_start=3600"):
                with self.subTest(held=held, change=change):
                    self.sql("begin")
                    try:
                        if held:
                            self.sql("""insert into private.personality_jobs(user_id,import_id,revision,ready_at)
                                        values($1,gen_random_uuid(),repeat('a',64),now())""", [self.owner])
                            self.sql("""insert into private.campus_profile_runs(user_id,import_id,revision,
                                        sources,authorized_until,call_limit,pipeline,state)
                                        select user_id,import_id,revision,array['chatgpt'],now()+interval '1 hour',
                                           2,'campus-us-sol61','held'
                                        from private.personality_jobs where user_id=$1""", [self.owner])
                        self.sql(f"""
                            create function private.fixture_race() returns trigger language plpgsql as $$
                            begin {change}; return new; end $$;
                            create trigger fixture_race after insert or update on private.personality_jobs
                                for each row execute function private.fixture_race();
                        """)
                        self.assertEqual(self.request(**request), "unavailable")
                        state, = self.sql("""select
                            (select count(*)::int from private.personality_jobs where user_id=$1) jobs,
                            (select count(*)::int from private.campus_profile_runs
                                where user_id=$1 and state='held' and revision=repeat('a',64)) held,
                            (select count(*)::int from private.personality_photo_inputs where user_id=$1) photos,
                            (select count(*)::int from private.campus_profile_consent where user_id=$1) grants,
                            (select jobs_left from private.campus_profile_routes where user_id=$1) remaining""",
                            [self.owner])
                        self.assertEqual(state, dict(jobs=int(held), held=int(held), photos=0, grants=0, remaining=1))
                        self.assertEqual(self.budget(), dict(jobs_left=1, calls_left=3))
                    finally:
                        self.sql("rollback")
        self.assertEqual(self.request(**request), "queued")

    def test_already_saturated_window_does_not_prepare_a_snapshot(self):
        self.enable()
        self.sql("begin")
        try:
            # One hour is too short for a start and its reserved finish interval.
            self.sql("""
                update private.campus_profile_budget set seconds_per_start=3600;
                create or replace function api.request_personality_analysis(p_import_id uuid,p_photo_manifest jsonb)
                returns boolean language plpgsql set search_path='' as $$
                begin raise exception 'Unexpected snapshot preparation'; end $$;
            """)
            self.assertEqual(self.request(), "unavailable")
            self.assertEqual(self.budget(), dict(jobs_left=1, calls_left=3))
        finally:
            self.sql("rollback")

    def test_backlog_rechecks_signal_and_time_limits_before_charging(self):
        self.enable()
        other, batch = str(uuid4()), str(uuid4())
        self.sql(self.fixture.seed_sql(other, batch))
        self.sql("delete from private.personality_jobs where user_id=$1", [other])
        self.addCleanup(self.sql, "delete from private.campus_profile_runs where user_id=$1", [other])
        self.route(other)
        self.sql("update private.campus_profile_budget set jobs_left=2,calls_left=4")
        self.sql("update private.campus_profile_dispatch set remaining=1")
        self.assertEqual(self.request(), "queued")
        self.assertEqual(self.request(owner=other,batch=batch), "unavailable")
        self.sql("update private.campus_profile_dispatch set remaining=2")
        self.sql("update private.campus_profile_budget set seconds_per_start=180")
        self.sql("update private.campus_profile_routes set expires_at=now()+interval '8 minutes' where user_id=$1",
                 [other])
        self.assertEqual(self.request(owner=other,batch=batch), "unavailable")
        self.assertEqual(self.budget(), dict(jobs_left=1,calls_left=2))
        self.assertEqual(self.sql("select from private.personality_jobs where user_id=$1", [other]), [])
        self.assertEqual(self.revoke(), "revoked")
        self.assertEqual(self.request(owner=other,batch=batch), "queued")
        self.assertEqual(self.budget(), dict(jobs_left=0,calls_left=0))

    def test_busy_dispatcher_heartbeat_checks_capability_without_spending(self):
        self.enable()

        def heartbeat(token):
            try:
                self.sql("set role anon")
                return self.sql("select public.written_profile_heartbeat($1) as ok", [token])[0]["ok"]
            finally:
                self.sql("reset role")

        self.sql("update private.campus_profile_dispatch set last_tick=null")
        self.assertFalse(heartbeat("0"*64))
        with self.assertRaisesRegex(RuntimeError, "Dispatch denied"):
            heartbeat(None)
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            self.rpc("select public.written_profile_heartbeat($1)", [self.token])
        self.assertEqual(self.request(), "unavailable")
        self.assertTrue(heartbeat(self.token))
        self.assertEqual(self.request(), "queued")
        self.assertTrue(heartbeat(self.token))
        self.assertEqual(self.sql("select remaining,last_signal from private.campus_profile_dispatch"),
                         [dict(remaining=2, last_signal=None)])
        self.assertTrue(clock.signal(self.sql, self.token))
        self.sql("update private.campus_profile_dispatch set enabled_until=now()")
        self.assertFalse(heartbeat(self.token))

    def test_only_request_full_personality_input_after_photo_cutoff(self):
        self.enable()
        self.sql("""insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                  values ($1,'photos',0,now())""", [self.owner])
        # Instrument only this disposable transaction. The authentic revision
        # must still be computed for the frozen selection, including zero photos.
        self.sql("begin")
        try:
            self.sql("""
                alter function private.active_personality_input(uuid,uuid) rename to fixture_input;
                create function private.active_personality_input(p_owner uuid,p_import_id uuid)
                returns table(input_revision text,fingerprint text)
                language plpgsql stable strict set search_path='' as $$
                begin
                    if not exists(select from private.personality_photo_inputs
                                   where user_id=p_owner and import_id=p_import_id)
                    then raise exception 'Unexpected pre-cutoff input'; end if;
                    return query select * from private.fixture_input(p_owner,p_import_id);
                end $$;
                savepoint before_withdrawal;
            """)
            self.assertEqual(self.revoke(), "revoked")
            self.sql("rollback to before_withdrawal")
            manifest = dict(visibility="visible-only-v1", selection="visible-library-v1", photos=[], count=0)
            self.assertEqual(self.request(sources=SOURCES+["photos"], manifest=manifest), "queued")
            self.assertEqual(self.sql("""select revision=private.personality_revision(user_id) as pinned
                from private.campus_profile_consent where user_id=$1""", [self.owner]), [{"pinned": True}])
        finally:
            self.sql("rollback")

    def test_matching_legacy_job_without_photo_cutoff_never_reserves(self):
        self.enable()
        self.sql("""insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                  values ($1,'photos',1,now())""", [self.owner])
        self.assertTrue(self.rpc("select api.request_personality_analysis($1) as ok", [self.batch])["ok"])
        self.assertEqual(self.sql("select from private.personality_photo_inputs where user_id=$1", [self.owner]), [])
        manifest = dict(visibility="visible-only-v1", selection="visible-library-v1", photos=[], count=0)
        self.assertEqual(self.request(sources=SOURCES+["photos"], manifest=manifest), "denied")
        self.assertEqual(self.budget(), dict(jobs_left=1,calls_left=3))
        self.assertEqual(self.status(), "absent")
        self.assertIsNone(self.store.take())

    def test_preexisting_cutoff_cannot_authorize_a_narrower_first_cloud_selection(self):
        from test_profile_job import snapshot
        self.enable()
        self.sql("""insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                  values ($1,'photos',2,now())""", [self.owner])
        data, photos = snapshot(2)
        photos.files.pop("internal-import.json")
        for name, (version, size) in photos.files.items():
            self.sql("""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                       values('library-photos',private.import_storage_root($1::uuid)||'/'||$2,$1::uuid::text,
                              $3,jsonb_build_object('size',$4::integer))""", [self.owner, name, version, size])
        original = data["manifest"]
        narrower = dict(original, count=1, photos=original["photos"][:1])
        self.assertTrue(self.rpc("select api.request_personality_analysis($1,$2::jsonb) as ok",
                                 [self.batch, json.dumps(original)])["ok"])
        for candidate in (narrower, original):
            self.assertEqual(self.request(sources=SOURCES+["photos"], manifest=candidate), "denied")
        self.assertEqual(self.sql("select count(*)::int n from private.personality_photo_items where user_id=$1",
                                  [self.owner]), [{"n":2}])
        self.assertEqual(self.budget(), dict(jobs_left=1, calls_left=3))
        self.assertEqual(self.status(), "absent")
        self.assertIsNone(self.store.take())
        self.archive.read.assert_not_called()

    def test_photo_cutoff_budget_and_luna_to_sol(self):
        from test_profile_job import snapshot, respond
        self.enable()
        self.enterContext(patch.object(contract.worker.profile_job.prep.shutil, "which", return_value=None))
        self.sql("""insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                  values ($1,'photos',1,now())""", [self.owner])
        data, photos = snapshot(1)
        photos.files.pop("internal-import.json")
        name, = photos.files
        version, size = photos.files[name]
        self.sql("""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                   values('library-photos',private.import_storage_root($1::uuid)||'/'||$2,$1::uuid::text,
                          $3,jsonb_build_object('size',$4::integer))""", [self.owner, name, version, size])
        request = dict(sources=SOURCES+["photos"], manifest=data["manifest"])
        self.assertEqual(self.request(sources=request["sources"]), "denied")
        for photo_cap, byte_cap in ((0, size), (1, size-1)):
            self.sql("update private.campus_profile_budget set max_photos=$1,max_bytes=$2", [photo_cap, byte_cap])
            self.assertEqual(self.request(**request), "unavailable")
            self.assertEqual(self.sql("select from private.personality_photo_inputs where user_id=$1", [self.owner]), [])
        self.sql("update private.campus_profile_budget set max_photos=1,max_bytes=$1", [size])
        for bad in (None, 0, -1, "malformed", 5242881):
            self.sql("update storage.objects set metadata=$1::jsonb where owner_id=$2 and version=$3",
                     [json.dumps({"size":bad}), self.owner, version])
            self.assertEqual(self.request(**request), "unavailable")
            self.assertEqual(self.budget(), dict(jobs_left=1,calls_left=3))
        self.sql("update storage.objects set metadata=$1::jsonb where owner_id=$2 and version=$3",
                 [json.dumps({"size":size}), self.owner, version])
        self.assertEqual(self.request(**request), "queued")
        self.assertEqual(self.request(**request), "queued")
        self.assertEqual(self.budget(), dict(jobs_left=0, calls_left=0))
        self.archive.read.side_effect = lambda key, **kw: (photos.contents[key] if key == name
                                                           else self.fixture.consent_bytes(self.owner))
        self.send.side_effect = respond
        self.assertEqual(self.process()["status"], "complete")
        self.assertEqual(self.request(**request), "complete")
        self.assertEqual(self.counters(), dict(attempts=1, submitted=2, reserved_calls=3))
        self.assertEqual([json.loads(c.args[0])["model"] for c in self.send.call_args_list],
                         ["us.openai.gpt-6-luna", "us.openai.gpt-6.1-sol"])


class Operator(AdmissionFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sql(next(cls.fixture.MIGRATIONS.glob("0549_*.sql")).read_text())

    def test_operator_readback_is_aggregate_and_does_not_claim_work(self):
        def stats():
            try:
                self.sql("begin read only")
                row, = self.sql((contract.HERE / "operations.sql").read_text())
            finally:
                self.sql("rollback")
            self.assertFalse(any(value in json.dumps(row) for value in [self.owner,self.batch]))
            return row
        self.assertEqual(stats()["profile_dispatch"], "off")
        self.assertIsNone(stats()["oldest_queued_grant"])
        self.enable()
        self.assertEqual(stats()["profile_dispatch"], "fresh")
        self.assertEqual(self.request(), "queued")
        self.assertEqual(stats()["queued"], 1)
        self.assertTrue(stats()["oldest_queued_grant"])
        self.assertEqual(stats()["retained_reserved_calls"], 2)
        self.assertEqual(stats()["retained_submissions"], 0)
        self.assertEqual(stats()["reservations"], "exhausted")
        self.assertEqual(stats()["signals_left"], 2)
        self.assertTrue(clock.signal(self.sql, self.token))
        self.assertEqual(self.process()["status"], "complete")
        self.assertEqual(stats()["published"], 1)
        self.assertIsNone(stats()["oldest_queued_grant"])
        self.assertEqual(stats()["retained_submissions"], 1)
        self.assertEqual(stats()["retained_retries"], 0)
        self.sql("update private.campus_profile_dispatch set last_tick=now()-interval '4 minutes'")
        self.assertEqual(stats()["profile_dispatch"], "stale")
        self.sql("update private.campus_profile_dispatch set last_tick=now()+interval '4 minutes'")
        self.assertEqual(stats()["profile_dispatch"], "invalid")


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == contract.US,
            "use the US worker mode and an offline PGlite distribution")
class AdmissionUpgrade(TestCase):
    def test_upgrade_only_closed_known_baseline_and_preserve_access(self):
        from aws.campus.dispatch.test_pilot_art import ClosedPilot
        import upgrade_admission

        app = ClosedPilot()
        self.addCleanup(app.doClassCleanups)
        app.setUpClass()
        app.sql(app.stage)
        app.sql((contract.HERE.parent / "dispatch/pilot_art.sql").read_text())
        app.sql((contract.HERE / "digital_notebook.sql").read_text())
        upgrade = upgrade_admission.render()

        def definitions():
            return app.sql("""select oid::text,proowner::text,proacl::text,pg_get_functiondef(oid) as body
                from pg_proc where pronamespace='api'::regnamespace
                and proname in ('request_campus_profile','revoke_campus_profile') order by proname""")

        # Recreate the pinned 8f6db03 definitions in this disposable fixture.
        expected = definitions()
        self.assertEqual(len(expected), 2)
        app.sql((contract.HERE / "fixtures" / "admission_8f6db03.sql.txt").read_text())
        before = definitions()
        self.assertTrue(all(app.snapshot().values()))

        app.sql("""insert into private.campus_profile_budget(closes_at,jobs_left,calls_left,max_photos,max_bytes)
                   values(now()+interval '1 hour',1,3,10,50000)""")
        with self.assertRaisesRegex(RuntimeError, "fully closed"):
            app.sql(upgrade)
        app.sql("delete from private.campus_profile_budget")
        app.sql("alter function private.active_personality_reply(uuid,uuid) set statement_timeout='1s'")
        with self.assertRaisesRegex(RuntimeError, "eligibility helpers"):
            app.sql(upgrade)
        app.sql("alter function private.active_personality_reply(uuid,uuid) reset statement_timeout")

        # A mismatch on the second RPC must undo the first replacement too.
        for change, reset in (
            ("alter function api.revoke_campus_profile(uuid) set statement_timeout='1s'",
             "alter function api.revoke_campus_profile(uuid) reset statement_timeout"),
            ("grant execute on function api.revoke_campus_profile(uuid) to authenticated with grant option",
             "revoke grant option for execute on function api.revoke_campus_profile(uuid) from authenticated"),
        ):
            app.sql(change)
            drifted = definitions()
            with self.assertRaisesRegex(RuntimeError, "Unexpected installed function"):
                app.sql(upgrade)
            self.assertEqual(definitions(), drifted)
            app.sql(reset)
            self.assertEqual(definitions(), before)

        app.sql(upgrade)
        self.assertEqual(definitions(), expected)
        self.assertTrue(all(app.snapshot().values()))
        with self.assertRaisesRegex(RuntimeError, "Unexpected installed function"):
            app.sql(upgrade)
        self.assertEqual(definitions(), expected)
