"""Exercise the exact immutable Fargate command without a database or network."""
from contextlib import redirect_stdout
from base64 import b64encode
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
import signal
import sys
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from psycopg.conninfo import conninfo_to_dict

from aws.campus.joint import artwork


class Store:
    def __init__(self, lane):
        self.lane = lane
        self.ticket = uuid4()
        self.calls = []
        self.extra_grant = False
        self.revoked = False
        self.png = self.sample = None
        self.sample_access = self.sample_accepted = True
        self.reject_art = self.timeout = False
        self.invalid_paint = self.invalid_review = False
        self.cutout_issue = None
        self.requests = []

    def connect(self, dsn, **kwargs):
        props = conninfo_to_dict(dsn)
        assert props["sslmode"] == "verify-full" and props["sslrootcert"] == "/app/aws/ingestion/supabase-ca.pem"
        assert kwargs["prepare_threshold"] is None and kwargs["connect_timeout"] == 12
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        self.calls.append(sql)
        if "has_schema_privilege" in sql:
            assert args == ("written_joint_" + self.lane + "_job",)
            self.answer = (True,)
        elif "art_review_samples" in sql:
            self.answer = (self.sample_access,)
        elif "written_unified.retain_sample(" in sql:
            assert self.sample is None and self.requests[-1] == "paint"
            if self.sample_accepted:
                self.sample, = args
            self.answer = (self.sample_accepted,)
        elif "has_function_privilege" in sql:
            assert args[0].startswith("written_unified.")
            self.answer = (self.lane in args[0] or self.extra_grant,)
        elif "written_unified.lease_pet_art" in sql:
            self.answer = self.ticket, [dict(source="chewy", name="PrivateName", creator="Dog", item_id="pet-1",
                                             detail="Dog · Corgi", color="Red")]
        elif "written_unified.lease_origin_art" in sql:
            self.answer = self.ticket, "St. Louis", "US", "origin-v1"
        elif "written_unified." + self.lane + "_ticket_current" in sql:
            assert args == (self.ticket,)
            self.answer = (not self.revoked,)
        elif "written_unified.fail_origin_art(" in sql or (
                "written_unified.finish_pet_art(" in sql and args[1] == "retry"):
            self.answer = (True,)
        elif "written_unified.finish_" + self.lane + "_art" in sql:
            assert args[:2] == (self.ticket, "description" if self.lane == "pet" else "Gateway Arch")
            assert self.png is None
            self.png = args[2]
            self.answer = (True,)
        else:
            raise AssertionError(sql)
        return self

    def fake_https(self, host, timeout):
        assert host == "api.openai.com"

        class Reply:
            status = 200

            def request(reply, method, path, body=None, headers=None):
                if method == "GET":
                    assert path.startswith("/v1/models/")
                    reply.data = dict(id=path.split("/")[-1])
                    return
                payload = json.loads(body)
                if path.startswith("/v1/images/"):
                    assert payload["n"] == 1
                    stage = "paint"
                elif self.requests:
                    stage = "review"
                else:
                    stage = "screen" if self.lane == "pet" else "discovery"
                self.requests.append(stage)
                if self.timeout and stage == "paint":
                    raise TimeoutError("ambiguous")
                reply.data = artwork._fixture(self.lane, stage, payload)
                if stage == "paint" and self.invalid_paint:
                    # Retain a well-formed image, but fail the transparent silhouette requirement.
                    buf = BytesIO()
                    Image.new("RGBA", (1024, 1024)).save(buf, "PNG")
                    reply.data["data"][0]["b64_json"] = b64encode(buf.getvalue()).decode()
                if stage == "review" and self.invalid_review:
                    part = reply.data["output"][0]["content"][0]
                    part["text"] = json.dumps({"unknown-field": True, "likeness": "private-fixture",
                                               "clean_cutout": 1, "abstract_style": False})
                if stage == "review" and self.reject_art:
                    part = reply.data["output"][0]["content"][0]
                    checks = json.loads(part["text"])
                    checks["abstract_style" if self.lane == "pet" else "clean_print"] = False
                    part["text"] = json.dumps(checks)
                if stage == "review" and self.cutout_issue is not None:
                    part = reply.data["output"][0]["content"][0]
                    checks = json.loads(part["text"])
                    checks.update(clean_cutout=False, cutout_issue=self.cutout_issue)
                    part["text"] = json.dumps(checks)

            def getresponse(reply):
                return reply

            def read(reply, limit):
                return json.dumps(reply.data).encode()[:limit]

            def close(reply):
                pass

        return Reply()

    def fetchone(self):
        return self.answer


class JointArtwork(TestCase):
    def execute(self, db, success=True, live=False, retain=False, **env):
        dsn = ("host=aws-0-us-east-1.pooler.supabase.com port=6543 dbname=postgres "
               f"user=written_joint_{db.lane}_job.cijwovvfnudkphjhlvxs password=private-fixture")
        cfg = {"WRITTEN_DATABASE_URL": dsn, **env}
        cmd = artwork.worker(db.lane, live=live, retain=retain)
        self.assertLess(len(cmd.encode()), 40000)
        self.assertNotIn(dsn, cmd)
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        with patch.dict(os.environ, cfg, clear=True), patch.dict(sys.modules), \
             patch("os.umask"), patch("socket.socket.connect", side_effect=AssertionError("network")) as net, \
             patch("http.client.HTTPSConnection", side_effect=db.fake_https), \
             patch("psycopg.connect", side_effect=db.connect), patch("shutil.which", return_value=None), \
             redirect_stdout(StringIO()) as out, self.assertRaises(SystemExit) as done:
            for name in ("sticker_worker", "pet_artist", "pet_reference", "origin_art_worker"):
                sys.modules.pop(name, None)
            exec(compile(cmd, "<staging>", "exec"), {})
        net.assert_not_called()
        self.assertEqual(done.exception.code, int(not success), out.getvalue())
        for value in ("private-fixture", str(db.ticket), "PrivateName", "St. Louis"):
            self.assertNotIn(value, out.getvalue())
        return json.loads(out.getvalue())

    def test_real_queue_protocol_and_finishers(self):
        for lane, size, first in (("pet", (512, 512), "screen"), ("origin", (384, 576), "discovery")):
            db = Store(lane)
            result = self.execute(db)
            self.assertEqual(result["closed"], 1)
            self.assertEqual(result["transport"], "simulated")
            self.assertEqual(result["calls"], [first, "paint", "review"])
            self.assertEqual(sum("_ticket_current" in c for c in db.calls), 3)
            self.assertEqual(sum(".lease_" in c for c in db.calls), 1)
            with Image.open(BytesIO(db.png), formats=["PNG"]) as image:
                self.assertEqual((image.size, image.mode), (size, "RGBA"))
                self.assertEqual(image.getchannel("A").getextrema(), (0, 255))

    def test_preflight_never_leases(self):
        for lane in ("pet", "origin"):
            store = Store(lane)
            result = self.execute(store, WRITTEN_TEST_CHECK="1")
            self.assertTrue(result["check"])
            self.assertFalse(result["calls"])
            self.assertFalse(any(".lease_" in q for q in store.calls))
            store.extra_grant = True
            self.assertEqual(self.execute(store, False)["step"], "grants")

    def test_no_credentials_or_implicit_live_mode(self):
        for lane in ("pet", "origin"):
            db = Store(lane)
            for wrong in (dict(WRITTEN_ORIGIN_API_KEY="unexpected"), dict(WRITTEN_PET_API_KEY="unexpected"),
                          dict(SUPABASE_SERVICE_ROLE_KEY="unexpected"), dict(WRITTEN_DATABASE_URL="dbname=wrong"),
                          dict(PGHOST="wrong"), dict(SUPABASE_URL="https://other.invalid"), dict(live=True)):
                self.assertEqual(self.execute(db, False, **wrong)["step"], "configuration")
            self.assertFalse(db.calls)
        with self.assertRaises(ValueError):
            artwork.worker("pet", live="false")

    def test_revoked_pet_lease_cannot_publish(self):
        db = Store("pet")
        db.revoked = True
        self.assertEqual(self.execute(db, False)["step"], "screen")
        self.assertIsNone(db.png)

    def test_inputs_and_second_paint_refused_before_http(self):
        for lane in ("pet", "origin"):
            report = {"calls": []}
            artist = artwork._artist(lane, True, "fixture", report)
            with patch("http.client.HTTPSConnection.request") as request:
                with self.assertRaises(RuntimeError):
                    if lane == "pet":
                        artist.render("Dog · Poodle · White", None, lambda: None)
                    else:
                        from origin_art import Place
                        artist.discover(Place("Tokyo", "JP"))
                report["calls"] = ["screen", "paint", "review"]
                with self.assertRaises(RuntimeError):
                    artist._post("/v1/images/generations", {"n": 1})
                request.assert_not_called()

    def test_sample_precedes_review_and_never_overrides_it(self):
        for lane in ("pet", "origin"):
            credentials = {"WRITTEN_" + lane.upper() + "_API_KEY": "test"}
            for reject in (False, True):
                db = Store(lane)
                db.reject_art = reject
                result = self.execute(db, not reject, live=True, retain=True, **credentials)
                self.assertEqual(result["previewSHA256"], sha256(db.sample).hexdigest())
                self.assertEqual(result["previewBytes"], len(db.sample))
                self.assertEqual(db.requests, result["calls"])
                self.assertEqual(db.requests.count("paint"), 1)
                self.assertEqual(db.requests[-1], "review")
                self.assertEqual(db.png is None, reject)
                self.assertNotIn("cutoutIssue", result)
                if lane == "pet":
                    self.assertEqual(result["reviewChecks"], dict(likeness=True, clean_cutout=True,
                        watercolor=True, abstract_style=not reject, readable_at_small_size=True))
                    if reject:
                        self.assertEqual(result["step"], "review")
                else:
                    self.assertNotIn("reviewChecks", result)
                self.assertNotEqual(db.png, db.sample)
            db = Store(lane)
            self.execute(db, live=True, **credentials)
            self.assertIsNone(db.sample)
            self.assertIsNotNone(db.png)
            with self.assertRaises(ValueError):
                artwork.worker(lane, live=False, retain=True)

    def test_finish_and_malformed_review_have_distinct_redacted_diagnostics(self):
        for reason, step in (("invalid_paint", "finish"), ("invalid_review", "review")):
            db = Store("pet")
            setattr(db, reason, True)
            result = self.execute(db, False, live=True, retain=True, WRITTEN_PET_API_KEY="test")
            self.assertEqual(result["step"], step)
            self.assertEqual(db.requests.count("paint"), 1)
            self.assertEqual(sum(".lease_" in q for q in db.calls), 1)
            self.assertIsNone(db.png)
            if db.invalid_paint:
                self.assertNotIn("review", db.requests)
                self.assertNotIn("reviewChecks", result)
            else:
                self.assertEqual(result["reviewChecks"], {"abstract_style": False})
                self.assertNotIn("unknown-field", json.dumps(result))

    def test_only_valid_cutout_rejection_codes_reach_the_worker_report(self):
        for issue in ("paper_edge", "clipped_feature", "private-fixture", "none"):
            with self.subTest(issue=issue):
                db = Store("pet")
                db.cutout_issue = issue
                result = self.execute(db, False, live=True, WRITTEN_PET_API_KEY="test")
                self.assertEqual(result["step"], "review")
                self.assertEqual(result["reviewChecks"], dict(likeness=True, clean_cutout=False,
                    watercolor=True, abstract_style=True, readable_at_small_size=True))
                if issue in ("paper_edge", "clipped_feature"):
                    self.assertEqual(result["cutoutIssue"], issue)
                else:
                    self.assertNotIn("cutoutIssue", result)
                self.assertEqual(db.requests, ["screen", "paint", "review"])
                self.assertEqual(sum(".lease_" in q for q in db.calls), 1)
                self.assertIsNone(db.png)
                self.assertIsNone(db.sample)

    def test_ambiguous_paint_and_failed_retention_never_retry(self):
        for lane in ("pet", "origin"):
            credentials = {"WRITTEN_" + lane.upper() + "_API_KEY": "test"}
            for reason in ("timeout", "sample_accepted", "sample_access"):
                db = Store(lane)
                setattr(db, reason, reason == "timeout")
                self.execute(db, False, live=True, retain=True, **credentials)
                self.assertEqual(db.requests.count("paint"), int(reason != "sample_access"))
                self.assertNotIn("review", db.requests)
                self.assertIsNone(db.sample)
                self.assertIsNone(db.png)
