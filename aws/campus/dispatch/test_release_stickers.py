"""Offline checks for the combined pilot stack with invented deployment identifiers."""
import json
import os
import subprocess
import sys
from unittest import TestCase

import release_stickers
from stacks import att, ref
from test_release_workers import ACCOUNT, PREFIX, SECRETS, TARGET


DISPATCH = PREFIX + "dispatch-AbC123"
CONFIG = dict(TARGET, secrets=dict(SECRETS, dispatch=DISPATCH),
              subnets=["subnet-" + d * 17 for d in "01"])


class StickerRelease(TestCase):
    def test_closed_without_iam_or_invocation(self):
        doc = release_stickers.render(**CONFIG)
        resources = doc["Resources"]
        self.assertNotIn("Permit", resources)
        self.assertNotIn("secretsmanager:", json.dumps(doc))
        tick = resources["Tick"]["Properties"]
        self.assertNotIn("ReservedConcurrentExecutions", tick)
        self.assertNotIn("Environment", tick)
        for name in ("Role", "PetPull", "OriginPull"):
            self.assertEqual(set(resources[name]["Properties"]), {"AssumeRolePolicyDocument"})
        for name in ("PetJob", "OriginJob"):
            task = resources[name]["Properties"]
            self.assertNotIn("TaskRoleArn", task)
            self.assertNotIn("Secrets", task["ContainerDefinitions"][0])
        scope = {}
        exec(tick["Code"]["ZipFile"], scope)
        self.assertEqual(scope["handler"]({"force": True}, None), {"status": "disabled"})

    def test_schedule_always_disabled_with_references_to_this_stack(self):
        for armed in (False, True):
            doc = release_stickers.render(**CONFIG, armed=armed)
            r = doc["Resources"]
            self.assertEqual(r["Cluster"]["Type"], "AWS::ECS::Cluster")
            self.assertEqual(r["Heartbeat"]["Properties"]["State"], "DISABLED")
            self.assertEqual(r["Heartbeat"]["Properties"]["Targets"][0]["Arn"], att("Tick"))
            self.assertEqual(r["InvokeConfig"]["Properties"]["MaximumRetryAttempts"], 0)
            self.assertEqual([doc["Outputs"][name]["Value"] for name in
                              ("Cluster", "Rule", "Tick", "PetJob", "OriginJob")],
                             [att("Cluster"), ref("Heartbeat"), ref("Tick"), ref("PetJob"), ref("OriginJob")])

    def test_armed_grants_are_limited_to_the_approved_targets(self):
        resources = release_stickers.render(**CONFIG, armed=True)["Resources"]
        tick = resources["Tick"]["Properties"]
        self.assertEqual(tick["ReservedConcurrentExecutions"], 1)
        self.assertEqual(tick["Environment"]["Variables"], {
            "PROJECT": CONFIG["project"], "CLUSTER": att("Cluster"), "GROUP": att("Network", "GroupId"),
            "SUBNETS": ",".join(CONFIG["subnets"]), "DISPATCH_SECRET": DISPATCH,
            "PET_TASK": ref("PetJob"), "ORIGIN_TASK": ref("OriginJob")})
        permit = resources["Permit"]["Properties"]
        self.assertEqual(permit["SourceArn"], att("Heartbeat"))
        self.assertEqual(permit["SourceAccount"], ACCOUNT)
        grants = resources["Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        actions = {s["Action"]: s for s in grants if isinstance(s["Action"], str)}
        self.assertEqual(actions["secretsmanager:GetSecretValue"]["Resource"], DISPATCH)
        self.assertEqual(actions["ecs:RunTask"]["Resource"], [ref("PetJob"), ref("OriginJob")])
        for action in ("ecs:RunTask", "ecs:ListTasks"):
            self.assertEqual(actions[action]["Condition"], {"ArnEquals": {"ecs:cluster": att("Cluster")}})
        self.assertEqual(actions["iam:PassRole"]["Resource"], [att("PetPull"), att("OriginPull")])
        self.assertEqual(actions["iam:PassRole"]["Condition"],
                         {"StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}})
        for lane in ("pet", "origin"):
            pull = resources[lane.title() + "Pull"]["Properties"]
            policy = pull["Policies"][0]["PolicyDocument"]["Statement"]
            self.assertEqual([s["Resource"] for s in policy if s["Action"] == "secretsmanager:GetSecretValue"],
                             [[SECRETS[lane + "_database"], SECRETS[lane + "_artist"]]])

    def test_invalid_targets_and_metadata_cannot_arm(self):
        for change in [dict(subnets=["subnet-" + "0" * 17] * 2), dict(subnets=["wrong", "other"]),
                       dict(secrets=SECRETS), dict(project="a" * 20), dict(armed=1),
                       dict(secrets=dict(SECRETS, dispatch=SECRETS["pet_artist"])),
                       dict(secrets=dict(SECRETS, dispatch=DISPATCH.replace(ACCOUNT, "2" * 12)))]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                release_stickers.render(**dict(CONFIG, **change))
        for flags, data, expected in [([], CONFIG, False), (["--arm"], CONFIG, True),
                                      ([], dict(CONFIG, armed=True), None), (["--ar"], CONFIG, None)]:
            proc = subprocess.run([sys.executable, "-B", release_stickers.__file__, *flags],
                                  input=json.dumps(data), capture_output=True, text=True,
                                  env={"PATH": os.defpath}, timeout=20)
            if expected is None:
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
            else:
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout), release_stickers.render(**CONFIG, armed=expected))
