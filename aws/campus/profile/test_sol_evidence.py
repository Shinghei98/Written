"""Synthetic student leases only. No cloud access, account files or credentials."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / directory) for directory in ("aws/private_sol", "aws/experiments/nova")]

import sol_evidence as bridge
import test_anchor_review
import test_profile_job


def authorized(data):
    return dict(data, pipeline=bridge.anchor_review.SOL_PIPELINE,
                sol_policy=bridge.anchor_review.SOL_POLICY, sol_history=[])


class StudentEvidence(TestCase):
    def setUp(self):
        # Use the existing importer fixtures for the exact connection shapes.
        self.case = test_anchor_review.PersonalSources()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.data = authorized(self.case.data)
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("CLI access")))
        words = "carving paint square wood studio chess played clay hiking woods ceramics".split()
        vocab = bridge.filters.Vocabulary(words, (), ())
        vocab.names = set()
        self.enterContext(patch.object(bridge, "_vocabulary", return_value=vocab))
        geo = bridge.calendar_places.CityIndex([dict(name="Madison", countrycode="US")],
                                               [dict(name="United States", iso="US")])
        self.enterContext(patch.object(bridge, "_cities", return_value=geo))
        reader = bridge.vision.anchor_reader
        fake = {"WRITTEN_PROFILE_OPENAI_API_KEY": "offline"}
        self.enterContext(patch.object(reader, "os", SimpleNamespace(environ=fake, getenv=fake.get)))
        self.send = self.enterContext(patch.object(reader, "_submit", side_effect=self.respond))
        self.reserve, self.record, self.guard = (Mock(return_value=True) for _ in range(3))

    def respond(self, body, *args):
        packet = json.loads(body)
        self.assertEqual(packet["model"], bridge.vision.anchor_reader.LUNA)
        self.assertIs(packet["store"], False)
        count = len(packet["input"][0]["content"]) - 1
        part = dict(type="output_text", text=json.dumps({"o": [[i+1, "A square with red paint."]
                                                              for i in range(count)]}))
        return dict(model=packet["model"], status="completed", store=False,
                    output=[dict(type="message", role="assistant", status="completed", content=[part])],
                    usage=dict(input_tokens=20, output_tokens=10))

    def ticket(self, source):
        data = authorized(self.case.source(source))
        if source in bridge.anchor_observations.ACTIONS:
            link, = [r for r in self.data["links"] if r["source"] == source]
            data["connection"] = dict(link, record_count=len(data["records"]))
        return data

    def global_review(self, data=None, archive=None):
        return bridge.full_stages(data or self.data, archive or self.case.archive, self.guard,
                                  reserve=self.reserve, record=self.record)

    def test_new_connection_then_joint_review_over_all_supported_routes(self):
        health = self.ticket("health")
        health["records"][0]["extra"].update(started_at="2025-01-04T12:00:00Z")
        self.assertEqual(set(self.data["sources"]), bridge.prep.SUPPORTED)
        seen = {}
        for source in sorted(bridge.prep.SUPPORTED - {"chatgpt"}):
            with self.subTest(source=source):
                ticket = self.ticket(source)
                stage = bridge.source_stage(ticket, self.guard)
                self.assertTrue(stage["cards"])
                self.assertEqual(stage["id"], bridge.engine.core._group(source))
                self.assertEqual(stage, bridge.source_stage(dict(ticket, **{"import":str(uuid4())}), self.guard))
                seen[source] = stage["cards"]
        self.assertIn("26 minutes", json.dumps(seen["health"]))
        self.assertIn("Madison", json.dumps(seen["location"]))
        self.assertIn("woods", json.dumps(seen["photos"]))
        self.assertIn("carving wood", json.dumps(seen["twitter"]))
        self.send.assert_not_called()
        both = ["apple_music","music_library"]
        dual = dict(self.ticket(both[0]), sources=both,
                    records=[r for r in self.data["records"] if r["source"] in both])
        prior = bridge.source_stage(dual, self.guard)
        stages, meta = self.global_review()
        current = {s["id"]:s for s in stages}
        self.assertEqual(prior, current["apple_music"])
        self.assertEqual(len(current), len(bridge.prep.SUPPORTED)-2)
        self.assertNotIn("health", current)
        self.assertNotIn("26 minutes", json.dumps(stages))
        for source, cards in seen.items():
            if source not in ("photos","health"):
                for card in cards:
                    self.assertIn(card, current[bridge.engine.core._group(source)]["cards"])
        self.assertEqual(stages[-1]["id"], "combined")
        self.assertIn("chess", stages[-1]["cards"][0]["context"])
        self.assertEqual(meta, dict(provider="chatgpt",
                         detail_sha256=sha256(self.data["records"][0]["detail"].encode()).hexdigest()))
        self.assertIn("paint", json.dumps(current["photos"]))
        for private in ("private-", "private_handle", self.data["owner"], self.data["import"], self.case.run_id):
            self.assertNotIn(private, json.dumps([seen, stages]))

    def test_public_slots_only_no_untyped_detail_creator_or_external_identifiers(self):
        data = self.ticket("youtube")
        row, = data["records"]
        row.update(detail="forbidden commentary",creator="forbidden subscription owner")
        data["records"] += [
            dict(row, item_id="a", data_type="liked_video", name="Wood · Clay", creator="Ceramics",
                 extra=dict(description="forbidden description")),
            dict(row, item_id="b", data_type="liked_video", name="", creator=""),
            dict(row, item_id="c", data_type="playlist_item", creator="forbidden playlist owner"),
            dict(row, item_id="d", name=self.data["owner"])]
        seen = json.dumps(bridge.source_stage(data, self.guard))
        self.assertIn("Ceramics", seen)
        self.assertNotIn("forbidden", seen)
        self.assertNotIn(self.data["owner"], seen)
        game = self.ticket("steam")
        game["records"][0].update(detail="forbidden never played", extra=dict(playtime_forever=327))
        text = json.dumps(bridge.source_stage(game, self.guard))
        self.assertIn("playtime_forever=327", text)
        self.assertNotIn("never played", text)
        purchase = self.ticket("amazon")
        purchase["records"][0].update(name="",detail="forbidden purchase notes")
        self.assertNotIn("forbidden",json.dumps(bridge.source_stage(purchase, self.guard)))

    def test_x_bios_without_names_or_contact_strings(self):
        data = self.ticket("twitter")
        page, = data["pages"]
        page.update(endpoint="following", items=[dict(id="example",name="Hiking",
                    username="woods",description="Ceramics @wood")])
        stage = bridge.source_stage(data, self.guard)
        self.assertEqual([c["context"] for c in stage["cards"]],["ceramics"])
        page["captured_at"] = "2024-11-01T00:00:00Z"
        with self.assertRaises(ValueError):
            bridge.source_stage(data, self.guard)

    def test_calendar_terms_status_and_mirrors_without_raw_text(self):
        cards = []
        for source in sorted(bridge.prep.CALENDARS):
            ticket = self.ticket(source)
            row, = ticket["records"]
            row.update(name="Studio for Ceramics", detail="forbidden venue")
            row["extra"].update(invited="1", calendar="forbidden owner", notes="forbidden note")
            card, = bridge.source_stage(ticket, self.guard)["cards"]
            self.assertEqual(card["context"], "ceramics studio · Invitation, acceptance unknown")
            cards.append(card)
            row["extra"]["status"] = "cancelled"
            self.assertEqual(bridge.source_stage(ticket, self.guard)["cards"], [])
        self.assertEqual(len({c["event"] for c in cards}), 1)
        self.assertEqual(len({c["id"] for c in cards}), len(bridge.prep.CALENDARS))

    def test_calendar_stays_a_plan_after_its_scheduled_time(self):
        ticket = self.ticket("google_calendar")
        ticket["records"][0]["distilled_at"] = "2025-01-08T12:00:00Z"
        stage = bridge.source_stage(ticket, self.guard)
        self.assertEqual(stage["cards"][0]["action"],"Future plan")
        joint, _ = self.global_review()
        self.assertIn(stage, joint)

    def test_health_uses_current_summary_not_update_timestamps_as_events(self):
        data = self.ticket("health")
        data["connection"]["connected_at"] = "2025-01-01T00:00:00Z"
        row = data["records"][0]
        row["extra"]["started_at"] = "2025-01-03T08:00:00Z"
        row["distilled_at"] = "2025-01-04T00:00:00Z"
        self.assertIn("26 minutes", json.dumps(bridge.source_stage(data, self.guard)))
        row["distilled_at"] = "2025-01-11T00:00:00Z"
        with self.assertRaises(ValueError):
            bridge.source_stage(data, self.guard)

    def test_rejects_wrong_ticket_owner_source_or_consent(self):
        ticket = self.ticket("amazon")
        for d in [dict(ticket, owner=str(uuid4())), dict(ticket, sources=["steam"]),
                  dict(ticket,sol_policy="wrong"), dict(ticket,pipeline="campus-us-nova-pro"),
                  dict(ticket,kind="global"), self.ticket("chatgpt")]:
            with self.assertRaises(ValueError):
                bridge.source_stage(d, self.guard)
        self.guard.side_effect = [True, False]
        with self.assertRaises(ValueError):
            bridge.source_stage(ticket, self.guard)
        self.send.assert_not_called()

    def test_rejects_mismatched_personality_or_archive_before_luna(self):
        for fail in ("personality","owner","file"):
            data, archive = test_profile_job.snapshot(1)
            if fail == "personality":
                data["records"][0]["extra"]["import_id"] = str(uuid4())
            elif fail == "owner":
                data["records"][0]["user_id"] = str(uuid4())
            else:
                data["versions"][next(iter(data["versions"]))] = str(uuid4())
            with self.assertRaises(ValueError):
                self.global_review(authorized(data), archive)
        self.send.assert_not_called()

    def test_luna_uses_verified_stripped_jpegs_and_bounded_reservations(self):
        data, archive = test_profile_job.snapshot(26)
        stages, _ = self.global_review(authorized(data), archive)
        self.assertEqual(len(next(s for s in stages if s["id"]=="photos")["cards"]), 26)
        self.assertEqual([c.kwargs["image_count"] for c in self.reserve.call_args_list], [25,1])
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.record.call_count, 2)
        for i, send in enumerate(self.send.call_args_list):
            reserve, record = self.reserve.call_args_list[i], self.record.call_args_list[i]
            self.assertEqual(reserve.args, record.args[:2])
            self.assertEqual(reserve.args[0],data["owner"])
            for private in (data["owner"], data["import"], "2025-01", data["manifest"]["photos"][0]["file"]):
                self.assertNotIn(private.encode(), send.args[0])

    def test_hidden_or_tampered_upload_fails_before_first_send(self):
        for field, invalid in [("isHidden", True), ("sha256", "0"*64)]:
            data, archive = test_profile_job.snapshot(26)
            data["manifest"]["photos"][-1][field] = invalid
            with self.assertRaises(ValueError):
                self.global_review(authorized(data), archive)
        self.reserve.assert_not_called()
        self.send.assert_not_called()

    def test_reservation_denied_or_receipt_lost_no_retries(self):
        for denied in ("reserve", "record"):
            data, archive = test_profile_job.snapshot(1)
            self.reserve.return_value = denied != "reserve"
            self.record.return_value = denied != "record"
            with self.assertRaises((ValueError, bridge.vision.anchor_reader.ReaderError)):
                self.global_review(authorized(data), archive)
            self.assertEqual(self.send.call_count, int(denied == "record"))

    def test_no_photo_grant_no_vision(self):
        data, archive = test_profile_job.snapshot()
        stages, _ = self.global_review(authorized(data), archive)
        self.assertEqual([s["id"] for s in stages], ["amazon","combined"])
        self.reserve.assert_not_called()
        self.send.assert_not_called()

    def test_music_mirror_and_earlier_single_library_review(self):
        for row in self.data["records"]:
            if row["source"] in bridge.filters.MUSIC:
                row.update(name="Cloud Waltz",creator="North",extra=dict(album="Tree",plays=6))
        for prior_source in (None,"apple_music","music_library"):
            with self.subTest(prior=prior_source):
                if prior_source:
                    prior = bridge.source_stage(self.ticket(prior_source), self.guard)
                    self.data["sol_history"] = [dict(source=prior_source, record=dict(stage=prior))]
                stages, _ = self.global_review()
                cards = next(s for s in stages if s["id"] == "apple_music")["cards"]
                if prior_source:
                    self.assertEqual(len(cards), 2)
                    self.assertIn(prior["cards"][0], cards)
                    self.assertEqual(cards[0]["event"], cards[1]["event"])
                else:
                    self.assertEqual(len(cards), 1)
                    self.assertEqual(cards[0]["source"],"music_library")
                    self.assertEqual(cards[0]["mirror"]["source"],"apple_music")

    def test_current_personality_provider_only_and_unknown_record_types_excluded(self):
        for provider in bridge.prep.PERSONALITY_PROVIDERS:
            data, archive = test_profile_job.snapshot()
            data["records"][0]["extra"]["provider"] = provider
            data["records"].append(dict(data["records"][1], name="forbidden",data_type="other"))
            stages, meta = self.global_review(authorized(data), archive)
            self.assertNotIn("forbidden",json.dumps(stages))
            self.assertEqual(meta["provider"], provider)
            self.assertEqual(stages[-1]["cards"][0]["source"], provider)
            self.assertNotIn(data["records"][0]["detail"], json.dumps(stages))


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == "campus-us-sol61",
            "requires the disposable pre-upgrade campus fixture")
class StudentEvidenceSQL(TestCase):
    def test_health_isolation_and_uploaded_photo_through_joint_publication(self):
        import sol_runtime
        import test_sol_student_sql as student

        case = student.StudentBridge()
        self.addCleanup(case.doCleanups)
        case.setUp()
        db, sql, who = case.db, case.sql, case.app.owner
        # The existing disposable budget tests use deliberately tiny units.
        sql("update private.campus_spend_lane set unit_max=10,student_units=100 where lane='profile'")
        sql("""update private.campus_profile_budget set jobs_left=25,calls_left=50;
               update private.campus_profile_dispatch set remaining=40""")
        sources = db.route()["allowed_sources"]
        self.assertEqual(set(sources), bridge.prep.SUPPORTED)
        db.connect(*(set(sources)-set(student.previous.SOURCES)))
        db.current_archive()
        selection = str(uuid4())
        sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
            values ($1,'photos','photo_summary','library','Photo library',$2::jsonb,now()),
                   ($1,'health','workout','training','Rowing',
                     '{"duration_min":"26","started_at":"2025-01-04T12:00:00Z","device":"private-device"}',now()),
                   ($1,'location','place','current','private-address','{"city":"Madison","country":"US"}',now())""",
            [who, json.dumps({"sample":selection,"images":"100"})])
        sql("update public.source_connections set last_distilled_at=now() where source in ('location','health','photos')")
        db.music_rows()
        examples = test_anchor_review.PersonalSources()
        examples.setUp()
        self.addCleanup(examples.doCleanups)
        for name, (kind,title,extra) in examples.rows.items():
            if name not in {"health","location","apple_music","music_library","chewy"}:
                sql("""insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
                       values($1,$2,$3,'current',$4,$5::jsonb,now())""", [who,name,kind,title,json.dumps(extra)])
        images, photos = test_profile_job.snapshot(1)
        photo, = images["manifest"]["photos"]
        version, size = photos.files[photo["file"]]
        sql("""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
            values('library-photos',private.import_storage_root($1::uuid)||'/'||$2,$1::uuid::text,
                   $3,jsonb_build_object('size',$4::integer))""", [who, photo["file"], version, size])
        case.app.archive.read.side_effect = lambda k, **kw: (photos.contents[k] if k == photo["file"]
                                                              else case.app.fixture.consent_bytes(who))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        vocab = bridge.filters.Vocabulary("chess origami pottery played paint square".split(), (), ())
        vocab.names = set()
        self.enterContext(patch.object(bridge, "_vocabulary", return_value=vocab))
        geo = bridge.calendar_places.CityIndex([dict(name="Madison", countrycode="US")],
                                               [dict(name="United States", iso="US")])
        self.enterContext(patch.object(bridge, "_cities", return_value=geo))

        def current(action="current", phase=None):
            return case.worker("campus_profile_guard($1,$2,$3)",ticket,action,phase)

        def respond(body, timeout, key, project):
            request = json.loads(body)
            self.assertEqual(project, "offline-project")
            self.assertFalse(request["store"])
            for private in ("private-",who,photo["file"]):
                self.assertNotIn(private.encode(),body)
            content = request["input"][0]["content"]
            if data.get("kind") == "source":
                self.assertEqual(request["model"],reader.SOL)
                self.assertEqual(len(content),1)
                self.assertEqual("26 minutes" in content[0]["text"], data["source"]=="health")
                result = case.empty()
            elif request["model"] == reader.LUNA:
                self.assertEqual(len(content),2)
                result = {"o":[[1,"A square with red paint."]]}
            else:
                self.assertEqual(request["model"],reader.SOL)
                self.assertEqual(len(content),1)
                for value in ("Recorded workout","26 minutes"):
                    self.assertNotIn(value,content[0]["text"])
                for value in ("pottery","paint","origami","Madison"):
                    self.assertIn(value,content[0]["text"])
                result = case.empty()
            part = dict(type="output_text", text=json.dumps(result))
            return dict(model=request["model"],status="completed",store=False,usage=dict(input_tokens=20,output_tokens=10),
                        output=[dict(type="message",role="assistant",status="completed",content=[part])])

        reader = bridge.vision.anchor_reader
        env = dict(WRITTEN_PROFILE_OPENAI_API_KEY="offline", WRITTEN_PROFILE_OPENAI_PROJECT="offline-project")
        self.enterContext(patch.object(reader,"os",SimpleNamespace(environ=env,getenv=env.get)))
        submit = self.enterContext(patch.object(reader,"_submit",side_effect=respond))
        store = SimpleNamespace(directory=case.app.store.directory,
                              sol_reserve=lambda k, units:case.worker("campus_sol_reserve($1,$2)",k,units))

        ordered = sorted(set(sources) - {"chatgpt", "music_library"})
        for source in ordered:
            if source == "photos":
                grant = case.read("request_campus_photo_anchors($1,$2::jsonb,20000,$3)", selection,
                                  json.dumps({"images":1,"counts":{"pottery":1}}),
                                  "campus-photo-anchors-sol-us-v1")
            else:
                policy = "campus-anchors-sol-us-music-v1" if source == "apple_music" else student.ANCHORS
                grant = case.read("request_campus_anchors($1,$2)",source,policy)
            self.assertEqual(grant["state"], "queued")
            job = case.take()
            data, ticket = job["data"], job["ticket"]
            self.assertNotIn("health", [s["source"] for s in data["sol_history"]])
            session = sol_runtime.Session(store,ticket,data,current,active=lambda:True)
            result = session.generate()
            self.assertTrue(result["record"]["stage"]["cards"])
            self.assertTrue(case.complete(job,result,result["sol_units"]))
        self.assertEqual(submit.call_count,len(ordered))
        submit.reset_mock()
        request = case.app.rpc("select state from api.request_campus_anchor_profile($1,$2::jsonb,$3,$4)",
                               [case.app.batch,json.dumps(images["manifest"]),sources,student.ANCHORS])
        self.assertEqual(request["state"], "queued")
        job = case.take()
        data, ticket = job["data"], job["ticket"]
        self.assertEqual([s["source"] for s in data["sol_history"]], [s for s in ordered if s != "health"])
        self.assertIn("health", [link["source"] for link in data["links"]])
        for key in ("records", "anchors", "corrections"):
            self.assertNotIn("health", [item["source"] for item in data[key]])

        session = sol_runtime.Session(store,ticket,data,current,active=lambda:True)
        result = session.generate(case.app.archive)
        self.assertEqual([json.loads(c.args[0])["model"] for c in submit.call_args_list],
                         [reader.LUNA,reader.SOL])
        self.assertTrue(case.complete(job,result,result["sol_units"]))
        self.assertEqual(case.app.counters()["reserved_calls"], 2)
        self.assertEqual(case.app.counters()["submitted"], 2)
        self.assertEqual(case.app.budget()["calls_left"], 50 - len(ordered) - 2)
