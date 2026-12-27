"""Execute the exact queue-free task locally with a fake clock and fake HTTP."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import sys
from unittest import TestCase
from unittest.mock import patch

from aws.campus.joint import infrastructure, pet_rehearsal, test_infrastructure as infra
from aws.campus.joint.test_artwork import Store


class CorgiRehearsal(TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch("time.time", return_value=1800000000))
        self.doc = pet_rehearsal.task(infra.ACCOUNT, infra.TAG, infra.SECRETS["pet_artist"])
        self.resources = self.doc["Resources"]
        self.job = self.resources["Job"]["Properties"]
        self.container, = self.job["ContainerDefinitions"]
        self.source, = self.container["Command"]
        self.model = Store("pet")
        self.env = {"AWS_REGION": "us-east-1", "AWS_EXECUTION_ENV": "AWS_ECS_FARGATE",
                    "WRITTEN_ORIGIN_FINISHER": "portable", "WRITTEN_PET_API_KEY": "private-fixture"}

    def invoke(self, *, live=False, ok=True):
        if live:
            self.env["WRITTEN_CORGI_RUN"] = infra.TAG
        with patch.dict(os.environ, self.env, clear=True), patch.dict(sys.modules), \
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
        for private in ("private-fixture", "Corgi", "iVBOR", "ambiguous", infra.TAG):
            self.assertNotIn(private, text)
        return json.loads(text)

    def test_scope(self):
        self.assertLess(len(json.dumps(self.doc)), 51000)
        self.assertEqual(set(self.resources), {"Logs", "Job", "Pull"})
        self.assertNotIn("TaskRoleArn", self.job)
        self.assertTrue(self.container["Image"].endswith("@" + infrastructure.ART_IMAGE))
        self.assertEqual(self.container["Secrets"],
                         [dict(Name="WRITTEN_PET_API_KEY", ValueFrom=infra.SECRETS["pet_artist"])])
        grants = self.resources["Pull"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        secret, = [g for g in grants if g["Action"] == "secretsmanager:GetSecretValue"]
        self.assertEqual(secret["Resource"], infra.SECRETS["pet_artist"])
        self.assertEqual(secret["Condition"]["DateLessThan"]["aws:CurrentTime"],
                         self.doc["Outputs"]["Expires"]["Value"])
        for key in ("origin_artist", "pet", "anon", "profile", "client"):
            with self.assertRaises(ValueError):
                pet_rehearsal.task(infra.ACCOUNT, infra.TAG, infra.SECRETS[key])
        with self.assertRaises(ValueError):
            pet_rehearsal.task(infra.ACCOUNT, "ordinary", infra.SECRETS["pet_artist"])

    def test_probe_by_default(self):
        self.assertTrue(self.invoke()["check"])
        self.assertEqual(self.accesses, 2)
        self.assertFalse(self.model.requests)

    def test_single_approved_painting(self):
        result = self.invoke(live=True)
        self.assertTrue(result["approved"])
        self.assertEqual(self.accesses, 5)
        self.assertEqual(self.model.requests, ["screen", "paint", "review"])
        self.assertEqual(len(result["reviewChecks"]), 5)
        self.assertTrue(all(result["reviewChecks"].values()))

    def test_clean_cutout_review_still_required(self):
        self.model.cutout_issue = "paper_edge"
        result = self.invoke(live=True, ok=False)
        self.assertEqual(result["cutoutIssue"], "paper_edge")
        self.assertIs(result["reviewChecks"]["clean_cutout"], False)
        self.assertNotIn("approved", result)
        self.assertNotIn("pngBytes", result)
        self.assertEqual(self.model.requests, ["screen", "paint", "review"])

    def test_no_retry_on_ambiguous_paint_response(self):
        self.model.timeout = True
        self.assertEqual(self.invoke(live=True, ok=False)["step"], "paint")
        self.assertEqual(self.model.requests, ["screen", "paint"])

    def test_wrong_binding_or_expired_task_never_contacts_model(self):
        for key, value in (("WRITTEN_CORGI_RUN", "ffffffff"), ("WRITTEN_DATABASE_URL", "fixture"),
                           ("AWS_REGION", "us-west-2"), ("WRITTEN_PET_READER", "other"),
                           ("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/unexpected")):
            with self.subTest(key=key), patch.dict(self.env, {key: value}):
                self.invoke(ok=False)
                self.assertEqual(self.accesses, 0)
        self.clock.return_value += 7200
        self.invoke(live=True, ok=False)
        self.assertEqual(self.accesses, 0)

    def test_expiry_between_screen_and_paint(self):
        start = self.clock.return_value
        self.clock.side_effect = [start, start + 1, start + 7200]
        self.invoke(live=True, ok=False)
        self.assertEqual(self.model.requests, ["screen"])
