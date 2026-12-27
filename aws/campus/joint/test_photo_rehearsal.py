"""Exercise the rendered ECS command without AWS, photo uploads or model calls."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from PIL import Image
from aws.campus.joint import photo_rehearsal, test_infrastructure as infra
from aws.campus.joint.test_artwork import Store


class PortraitRehearsal(TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch("time.time", return_value=1800000000))
        self.fixture = Path(self.enterContext(TemporaryDirectory())) / "sample.png"
        Image.new("RGB", (80, 70), "#552200").save(self.fixture, format="PNG")
        self.digest = sha256(self.fixture.read_bytes()).hexdigest()
        self.args = (infra.ACCOUNT, infra.TAG, infra.SECRETS["pet_artist"], self.fixture, self.digest)
        self.doc = photo_rehearsal.task(*self.args)
        self.resources = self.doc["Resources"]
        self.job = self.resources["Job"]["Properties"]
        self.container, = self.job["ContainerDefinitions"]
        self.source, = self.container["Command"]
        self.model = Store("pet")
        self.objects = {"portrait.jpg": self.fixture.read_bytes()}
        self.bucket = self.resources["Bucket"]["Properties"]["BucketName"]
        self.env = {"AWS_REGION": "us-east-1", "AWS_EXECUTION_ENV": "AWS_ECS_FARGATE",
                    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/fixture-task",
                    "WRITTEN_ORIGIN_FINISHER": "portable", "WRITTEN_PET_API_KEY": "private-fixture"}

    def get(self, **kwargs):
        self.assertEqual(kwargs, {"Bucket": self.bucket, "ExpectedBucketOwner": infra.ACCOUNT, "Key": "portrait.jpg"})
        return {"Body": BytesIO(self.objects["portrait.jpg"])}

    def put(self, **kwargs):
        self.assertEqual(kwargs["Bucket"], self.bucket)
        self.assertEqual(kwargs["ExpectedBucketOwner"], infra.ACCOUNT)
        self.assertEqual(kwargs["IfNoneMatch"], "*")
        self.assertEqual(kwargs["ServerSideEncryption"], "AES256")
        key = kwargs["Key"]
        self.assertIn(key, ("started", "approved.png"))
        if key in self.objects:
            raise PermissionError("duplicate")
        self.objects[key] = kwargs["Body"]

    def invoke(self, *, live=False, ok=True):
        if live:
            self.env["WRITTEN_PHOTO_RUN"] = infra.TAG
        mods = {k: MagicMock() for k in ("botocore", "botocore.credentials", "botocore.config", "botocore.session")}
        s3 = mods["botocore.session"].Session.return_value.create_client.return_value
        s3.get_object.side_effect = self.get
        s3.put_object.side_effect = self.put
        with patch.dict(os.environ, self.env, clear=True), patch.dict(sys.modules, mods), \
             patch("os.umask"), patch("socket.socket.connect", side_effect=AssertionError("network")) as net, \
             patch("http.client.HTTPSConnection", side_effect=self.model.fake_https) as http, \
             patch("psycopg.connect", side_effect=AssertionError("database")) as db, \
             redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err, \
             self.assertRaises(SystemExit) as done:
            sys.modules.pop("pet_artist", None)
            exec(compile(self.source, "<fixture>", "exec"), {})
        db.assert_not_called()
        net.assert_not_called()
        self.accesses = http.call_count
        self.assertEqual(err.getvalue(), "")
        text = out.getvalue()
        self.assertEqual(done.exception.code, int(not ok), text)
        self.assertLess(len(text), 512)
        for private in ("private-fixture", "Corgi", "iVBOR", "ambiguous", self.digest, self.bucket, infra.TAG):
            self.assertNotIn(private, text)
        return json.loads(text)

    def test_template_is_one_way_and_expires(self):
        self.assertLess(len(json.dumps(self.doc)), 51000)
        self.assertEqual(set(self.resources), {"Logs", "Job", "Pull", "Fixture", "Bucket", "Transport"})
        self.assertEqual(self.job["TaskRoleArn"], {"Fn::GetAtt": ["Fixture", "Arn"]})
        self.assertEqual(self.container["Secrets"], [
            dict(Name="WRITTEN_PET_API_KEY", ValueFrom=infra.SECRETS["pet_artist"])])
        rules = self.resources["Fixture"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        get, put = rules
        self.assertEqual(get["Action"], "s3:GetObject")
        self.assertEqual(get["Resource"], {"Fn::Sub": "${Bucket.Arn}/portrait.jpg"})
        self.assertEqual(put["Action"], "s3:PutObject")
        self.assertEqual(put["Resource"], [{"Fn::Sub": "${Bucket.Arn}/" + k} for k in ("started", "approved.png")])
        for rule in rules:
            self.assertEqual(rule["Condition"]["DateLessThan"]["aws:CurrentTime"], self.doc["Outputs"]["Expires"]["Value"])
        self.assertTrue(all(self.resources["Bucket"]["Properties"]["PublicAccessBlockConfiguration"].values()))

    def test_probe_is_read_only(self):
        self.assertTrue(self.invoke()["check"])
        self.assertEqual(self.accesses, 2)
        self.assertEqual(set(self.objects), {"portrait.jpg"})
        self.assertEqual(self.model.requests, [])

    def test_approved_result_bound_to_hash_and_only_one_attempt(self):
        result = self.invoke(live=True)
        self.assertEqual(result["basis"], "portrait")
        self.assertEqual(self.accesses, 5)
        self.assertEqual(self.model.requests, ["screen", "paint", "review"])
        self.assertEqual(len(result["reviewChecks"]), 5)
        self.assertTrue(all(result["reviewChecks"].values()))
        self.assertEqual(result["pngSHA256"], sha256(self.objects["approved.png"]).hexdigest())
        self.assertEqual(self.invoke(live=True, ok=False)["step"], "claim")
        self.assertEqual(self.model.requests, ["screen", "paint", "review"])

    def test_ambiguous_response_cannot_generate_a_second_image(self):
        self.model.timeout = True
        self.assertEqual(self.invoke(live=True, ok=False)["step"], "paint")
        self.assertEqual(self.invoke(live=True, ok=False)["step"], "claim")
        self.assertEqual(self.model.requests, ["screen", "paint"])
        self.assertNotIn("approved.png", self.objects)

    def test_review_rejection_never_records_an_image(self):
        self.model.reject_art = True
        result = self.invoke(live=True, ok=False)
        self.assertIs(result["reviewChecks"]["abstract_style"], False)
        self.assertEqual(self.model.requests, ["screen", "paint", "review"])
        self.assertNotIn("approved.png", self.objects)

    def test_bad_cutout_records_only_the_bounded_issue(self):
        self.model.cutout_issue = "paper_edge"
        result = self.invoke(live=True, ok=False)
        self.assertEqual(result["cutoutIssue"], "paper_edge")
        self.assertIs(result["reviewChecks"]["clean_cutout"], False)
        self.assertNotIn("approved.png", self.objects)

    def test_reference_and_environment_are_fixed(self):
        for key, value in (("WRITTEN_PHOTO_RUN", "ffffffff"), ("WRITTEN_DATABASE_URL", "fixture"),
                           ("AWS_REGION", "us-west-2"), ("WRITTEN_PET_READER", "other"),
                           ("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/unexpected")):
            with self.subTest(key=key), patch.dict(self.env, {key: value}):
                self.invoke(ok=False)
                self.assertEqual(self.accesses, 0)
        self.objects["portrait.jpg"] += b"changed"
        self.invoke(live=True, ok=False)
        self.assertEqual(self.accesses, 0)
        with self.assertRaises(ValueError):
            photo_rehearsal.task(*self.args[:-1], "a" * 64)

    def test_expired_task(self):
        self.clock.return_value += 7200
        self.invoke(live=True, ok=False)
        self.assertEqual(self.accesses, 0)
        self.assertNotIn("started", self.objects)
