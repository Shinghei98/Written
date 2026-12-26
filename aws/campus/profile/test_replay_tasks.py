"""Verify the two rehearsal identities cannot reach a paid model."""
import json
from unittest import TestCase

import profile_replay
import replay_tasks

ACCOUNT = "123456789012"
DIGEST = "sha256:" + "e" * 64
SECRET = f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/staging/profile/"
VPC = "vpc-" + "0" * 17
MODE = "campus-us-sol61"
FLAG = "synthetic-chess-v1"


class ReplayTasks(TestCase):
    def test_binding(self):
        binding = replay_tasks.PROJECT
        self.assertTrue(profile_replay.validate(binding, MODE, FLAG))
        self.assertFalse(profile_replay.validate("x" * 20, MODE, None))
        for args in ((binding, MODE, None), (binding, "campus-v1", FLAG),
                     ("x" * 20, MODE, FLAG), (binding, MODE, "true")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                profile_replay.validate(*args)

    def test_worker_has_no_model_grant(self):
        resources = replay_tasks.worker(ACCOUNT, DIGEST, VPC,
            SECRET + "password-Abcd12", SECRET + "anon-Efgh34")["Resources"]
        self.assertNotIn("bedrock", json.dumps(resources).lower())
        policies = resources["Worker"]["Properties"]["Policies"]
        self.assertEqual(len(policies), 1)
        grant, = policies[0]["PolicyDocument"]["Statement"]
        self.assertEqual(grant["Action"], "servicequotas:GetServiceQuota")
        task = resources["Task"]["Properties"]
        self.assertEqual(task["TaskRoleArn"], replay_tasks.stacks.att("Worker"))
        container, = task["ContainerDefinitions"]
        env = {x["Name"]: x["Value"] for x in container["Environment"]}
        self.assertTrue(profile_replay.validate(*(env["WRITTEN_PROFILE_" + name]
                                                 for name in ("REF", "MODE", "REPLAY"))))

    def test_client_has_no_task_role_or_worker_credentials(self):
        key = SECRET + "client-123abc"
        doc = replay_tasks.client(ACCOUNT, DIGEST, key)
        task = doc["Resources"]["Task"]["Properties"]
        self.assertNotIn("TaskRoleArn", task)
        container, = task["ContainerDefinitions"]
        self.assertTrue(container["ReadonlyRootFilesystem"])
        self.assertEqual(container["Secrets"], [dict(Name="WRITTEN_TEST_LOGIN", ValueFrom=key)])
        with self.assertRaises(ValueError):
            replay_tasks.client(ACCOUNT, DIGEST, key.replace("/client-", "/password-"))
        with self.assertRaises(ValueError):
            replay_tasks.client(ACCOUNT, "latest", key)
