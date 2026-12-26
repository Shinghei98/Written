"""Offline checks for the replay image and the single hosted ECS job."""
from hashlib import sha256
from io import BytesIO
import json
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import linked
import stacks
import stage
from test_stage import ACCOUNT, DIGESTS, OTHER


JOB = "01234567-89ab-4cde-8abc-0123456789ab"
SECRET = f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/staging/replay-0123456789ab4cde-AbC123"
SETTINGS = dict(project="p" * 20, job=JOB, secret=SECRET, vpc="vpc-0123456789abcdef0")


class Linked(unittest.TestCase):
    def test_overlay_contains_only_the_bridge_and_updated_rehearsal(self):
        data = linked.source()
        self.assertEqual(data, linked.source())
        with ZipFile(BytesIO(data)) as archive:
            self.assertEqual(archive.namelist(), [
                "aws/campus/artflow/check.py", "aws/campus/hosted/Dockerfile",
                "aws/campus/hosted/bridge.py", "aws/campus/integration/rehearse.py",
                "aws/ingestion/supabase-ca.pem"])
            for path in archive.namelist():
                self.assertEqual(archive.read(path), (stage.ROOT / path).read_bytes())

    def test_prevent_substituting_an_unverified_ca(self):
        with patch.object(linked, "CA_FINGERPRINT", "0" * 64), self.assertRaises(ValueError):
            linked.source()

    def test_build_verifies_source_and_pulls_only_the_verified_parent_before_offline_check(self):
        checksum = sha256(linked.source()).hexdigest()
        resources = linked.builder(ACCOUNT, checksum)["Resources"]
        source = resources["Project"]["Properties"]["Source"]
        self.assertEqual(source["Type"], "NO_SOURCE")
        commands = json.loads(source["BuildSpec"])["phases"]["build"]["commands"]
        download, = [c for c in commands if c.startswith("aws s3api get-object ")]
        self.assertIn(f"--key context/part0 --expected-bucket-owner {ACCOUNT}", download)
        verify, = [c for c in commands if "sha256sum" in c]
        self.assertIn(checksum, verify)
        unpack, = [c for c in commands if c.startswith("unzip ")]
        login, = [c for c in commands if c.startswith("aws ecr get-login-password ")]
        build, = [c for c in commands if c.startswith("docker build ")]
        check, = [c for c in commands if c.startswith("docker run ")]
        push, = [c for c in commands if c.startswith("docker push ")]
        sequence = [download, verify, unpack, login, build, check, push]
        self.assertEqual([c for c in commands if c in sequence], sequence)
        registry = stacks.registry(ACCOUNT, "integration")
        parent = json.loads((stage.ROOT / "aws/campus/integration/verified.json").read_text())["digest"]
        target = registry + ":stage-" + checksum[:16]
        self.assertIn(f"--build-arg PARENT={registry}@{parent} -f aws/campus/hosted/Dockerfile", build)
        self.assertIn("-t " + target, build)
        self.assertIn("--network none", check)
        self.assertTrue(check.endswith(target + " offline"))
        self.assertEqual(push, "docker push " + target)
        policy, = resources["BuildRole"]["Properties"]["Policies"]
        statements = policy["PolicyDocument"]["Statement"]
        layers, = [s for s in statements if "ecr:GetDownloadUrlForLayer" in s["Action"]]
        self.assertEqual(layers["Resource"], [
            f"arn:aws:ecr:us-east-1:{ACCOUNT}:repository/written-campus-staging/integration"])
        read, = [s for s in statements if "s3:GetObject" in s["Action"]]
        self.assertEqual(read["Resource"], [{"Fn::Sub": "${Bucket.Arn}/context/part0"}])
        self.assertNotIn("secretsmanager", json.dumps(resources).lower())

    def test_unverified_build_inputs_are_rejected(self):
        for invalid in ("latest", "a" * 63, "A" * 64, "b" * 64 + "\n"):
            with self.subTest(checksum=invalid), self.assertRaises(ValueError):
                linked.builder(ACCOUNT, invalid)
            with patch.object(linked, "PARENT", "sha256:" + invalid), self.assertRaises(ValueError):
                linked.builder(ACCOUNT, "a" * 64)
        with self.assertRaises(ValueError):
            linked.builder("wrong-account", "a" * 64)

    def test_bridge_only_receives_one_job_and_execution_role_injected_password(self):
        template = linked.task(ACCOUNT, DIGESTS[0], **SETTINGS)
        resources = template["Resources"]
        self.assertEqual(set(resources), {"Logs", "Pull", "Job", "Network"})
        self.assertEqual(template["Outputs"], {
            "Job": {"Value": stacks.ref("Job")}, "Logs": {"Value": stacks.ref("Logs")},
            "Group": {"Value": stacks.att("Network", "GroupId")}})
        job = resources["Job"]["Properties"]
        self.assertNotIn("TaskRoleArn", job)
        self.assertEqual(job["ExecutionRoleArn"], stacks.att("Pull"))
        self.assertEqual(job["RequiresCompatibilities"], ["FARGATE"])
        self.assertEqual(job["NetworkMode"], "awsvpc")
        container, = job["ContainerDefinitions"]
        self.assertEqual(container["Image"], stacks.registry(ACCOUNT, "integration") + "@" + DIGESTS[0])
        self.assertEqual(container["EntryPoint"] + container["Command"],
                         ["python", "-B", "aws/campus/hosted/bridge.py"])
        self.assertEqual(container["User"], "65534:65534")
        self.assertEqual(container["LinuxParameters"]["Capabilities"]["Drop"], ["ALL"])
        self.assertCountEqual(container["Environment"], [
            dict(Name="WRITTEN_TEST_HOST", Value="aws-0-us-east-1.pooler.supabase.com"),
            dict(Name="WRITTEN_TEST_PROJECT", Value=SETTINGS["project"]),
            dict(Name="WRITTEN_TEST_JOB", Value=JOB)])
        self.assertEqual(container["Secrets"], [dict(Name="WRITTEN_TEST_PASSWORD", ValueFrom=SECRET)])
        policy, = resources["Pull"]["Properties"]["Policies"]
        grants = [s for s in policy["PolicyDocument"]["Statement"] if "secretsmanager" in str(s["Action"])]
        self.assertEqual(grants, [stacks.allow("secretsmanager:GetSecretValue", SECRET)])
        group = resources["Network"]["Properties"]
        self.assertEqual(group["VpcId"], SETTINGS["vpc"])
        self.assertFalse(group.get("SecurityGroupIngress"))
        self.assertCountEqual(group["SecurityGroupEgress"], [
            dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0") for p in (443, 5432)])

    def test_reject_mismatched_job_secret_project_network_and_image(self):
        invalid = {
            "job": ["not-a-uuid", JOB.upper(), JOB.replace("-", ""),
                    JOB.replace("01234567-", "11234567-")],
            "project": ["p" * 19, "p" * 21, "P" * 20, "x" * 19 + "0"],
            "vpc": ["default", "sg-0123456789abcdef0", "vpc-abc", "vpc-" + "g" * 17],
            "secret": ["password", SECRET.replace(ACCOUNT, OTHER), SECRET.replace("us-east-1", "us-west-1"),
                       SECRET.replace("staging", "production"), SECRET.replace("replay", "pet"),
                       SECRET[:-1], SECRET + "*", SECRET.replace("01234567", "81234567")],
        }
        for key, values in invalid.items():
            for value in values:
                with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                    linked.task(ACCOUNT, DIGESTS[0], **{**SETTINGS, key: value})
        # A matching secret cannot authorize a non-v4 job.
        with self.assertRaises(ValueError):
            linked.task(ACCOUNT, DIGESTS[0], **dict(SETTINGS, job=JOB.replace("4cde", "1cde"),
                                                   secret=SECRET.replace("4cde", "1cde")))
        for digest in ("latest", DIGESTS[0][:-1], DIGESTS[0].upper()):
            with self.subTest(image=digest), self.assertRaises(ValueError):
                linked.task(ACCOUNT, digest, **SETTINGS)
