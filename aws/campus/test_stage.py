"""Render and inspect synthetic jobs locally. No AWS SDK, account or provider keys."""
import hashlib
import io
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import stacks
import stage


ACCOUNT = "123456789012"
OTHER = "999999999999"
DIGESTS = ["sha256:" + digit * 64 for digit in "ab"]
IMAGES = {k: stacks.registry(ACCOUNT, k) + "@" + d for k, d in zip(stacks.IMAGES, DIGESTS)}
SECRETS = {k: f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/staging/{k}-Abc123"
           for k in ("pet", "origin")}
ECS = f"arn:aws:ecs:us-east-1:{ACCOUNT}:"
BASE = dict(Cluster=ECS + "cluster/written-campus-staging-base-Cluster-abc", Group="sg-123abc",
            Subnet0="subnet-123", Subnet1="subnet-456",
            **{k.title() + "Uri": v.split("@")[0] for k, v in IMAGES.items()})


class Staging(unittest.TestCase):
    def test_sticker_image_includes_only_the_pinned_supabase_root(self):
        with zipfile.ZipFile(io.BytesIO(stage.source())) as bundle:
            self.assertEqual([x for x in bundle.namelist() if x.endswith(".pem")], [stage.SUPABASE_CA])
            pem = bundle.read(stage.SUPABASE_CA)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_verify_locations(cadata=pem.decode("ascii"))
            self.assertEqual(context.cert_store_stats()["x509_ca"], 1)
            dockerfile = bundle.read("aws/stickers/Dockerfile").decode()
            self.assertIn("WORKDIR /app", dockerfile)
            self.assertIn(f"COPY {stage.SUPABASE_CA} {stage.SUPABASE_CA}", dockerfile)
            self.assertIn(stage.SUPABASE_CA_SHA256, dockerfile)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            injected = root / stage.SUPABASE_CA
            injected.parent.mkdir(parents=True)
            injected.write_bytes(pem + pem)
            with self.assertRaisesRegex(ValueError, "Unexpected Supabase CA"):
                stage.archive_inputs(root, [stage.SUPABASE_CA])

    def test_source_matches_only_the_two_docker_contexts(self):
        expected = set()
        for folder in ("aws/campus/inference", "aws/stickers"):
            ignore = folder + "/Dockerfile.dockerignore"
            expected.update([folder + "/Dockerfile", ignore])
            rules = (stage.ROOT / ignore).read_text().splitlines()
            expected.update(line[1:] for line in rules if line.startswith("!"))
        data = stage.source()
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            self.assertEqual(bundle.namelist(), sorted(expected))
        self.assertEqual(stage.source(), data)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            first = sorted(expected)[0]
            (root / first).parent.mkdir(parents=True)
            (root / first).symlink_to(stage.ROOT / first)
            with self.assertRaisesRegex(ValueError, first):
                stage.source(root)

    def test_reject_foreign_or_unpinned_images_and_mismatched_keys(self):
        for bad in (IMAGES["inference"], IMAGES["art"].replace(ACCOUNT, OTHER),
                    BASE["ArtUri"] + ":latest", IMAGES["art"][:-1]):
            with self.assertRaises(ValueError):
                stacks.tasks(ACCOUNT, dict(IMAGES, art=bad))
        for live, keys in [((), SECRETS), (["pet"], {}), (["pet"], SECRETS), (["pilot"], {})]:
            with self.assertRaises(ValueError):
                stacks.tasks(ACCOUNT, IMAGES, live, keys)
        for bad in ("raw-value", SECRETS["origin"], SECRETS["pet"].replace(ACCOUNT, OTHER),
                    SECRETS["pet"].replace("staging", "production")):
            with self.assertRaises(ValueError):
                stacks.tasks(ACCOUNT, IMAGES, ["pet"], {"pet": bad})

    def test_dedicated_network_has_no_inbound_rules(self):
        resources = stacks.foundation()["Resources"]
        group = resources["Tasks"]["Properties"]
        self.assertFalse(group.get("SecurityGroupIngress"))
        self.assertEqual(group["SecurityGroupEgress"],
                         [dict(IpProtocol="tcp", FromPort=443, ToPort=443, CidrIp="0.0.0.0/0")])
        for name in ("Tasks", "Subnet0", "Subnet1"):
            self.assertEqual(resources[name]["Properties"]["VpcId"], stacks.ref("Network"))
        kinds = {r["Type"] for r in resources.values()}
        self.assertFalse(kinds & {"AWS::EC2::SecurityGroupIngress", "AWS::EC2::VPCPeeringConnection",
                                  "AWS::EC2::NatGateway", "AWS::ECS::Service"})

    def test_one_shot_jobs_and_least_privilege_per_lane(self):
        for live in (False, True):
            resources = stacks.tasks(ACCOUNT, IMAGES, stacks.LANES if live else (),
                                     SECRETS if live else {})["Resources"]
            for lane in ("inference", "pet", "origin"):
                name = lane.title()
                job = resources[name + "Job"]["Properties"]
                container, = job["ContainerDefinitions"]
                self.assertEqual(job["RequiresCompatibilities"], ["FARGATE"])
                self.assertEqual(job["NetworkMode"], "awsvpc")
                self.assertEqual(job["ExecutionRoleArn"], stacks.att(name + "Pull"))
                self.assertEqual(container["User"], "65534:65534")
                self.assertNotIn("Environment", container)
                image = "inference" if lane == "inference" else "art"
                self.assertEqual(container["Image"], IMAGES[image])
                if lane == "inference":
                    self.assertEqual(container["Command"], ["live" if live else "offline"])
                else:
                    self.assertEqual(container["EntryPoint"], ["python", "-B", "tools/staging_art.py"])
                    self.assertEqual(container["Command"], [lane] + (["--live"] if live else []))
                pull = resources[name + "Pull"]["Properties"]
                trust, = pull["AssumeRolePolicyDocument"]["Statement"]
                self.assertEqual(trust["Condition"]["StringEquals"]["aws:SourceAccount"], ACCOUNT)
                policy, = pull["Policies"]
                login, layers, logs, *extra = policy["PolicyDocument"]["Statement"]
                self.assertEqual(login["Action"], "ecr:GetAuthorizationToken")
                self.assertEqual(layers["Resource"],
                                 f"arn:aws:ecr:us-east-1:{ACCOUNT}:repository/written-campus-staging/{image}")
                self.assertEqual(logs["Resource"], stacks.att(name + "Logs"))
                key = SECRETS.get(lane) if live else None
                self.assertEqual(extra, [stacks.allow("secretsmanager:GetSecretValue", key)] if key else [])
                self.assertEqual(container.get("Secrets", []),
                                 [dict(Name=f"WRITTEN_{lane.upper()}_API_KEY", ValueFrom=key)] if key else [])
                if live and lane == "inference":
                    self.assertEqual(job["TaskRoleArn"], stacks.att("InferenceRuntime"))
                    runtime, = resources["InferenceRuntime"]["Properties"]["Policies"]
                    grant, = runtime["PolicyDocument"]["Statement"]
                    self.assertEqual(grant["Action"], "bedrock-mantle:CreateInference")
                    self.assertEqual(grant["Resource"], f"arn:aws:bedrock-mantle:us-east-1:{ACCOUNT}:project/default")
                    self.assertEqual(grant["Condition"]["StringEquals"]["bedrock-mantle:Model"],
                                     ["openai.gpt-6-luna", "openai.gpt-6.2-sol"])
                else:
                    self.assertNotIn("TaskRoleArn", job)

    def test_request_is_single_idempotent_and_bound_to_staging(self):
        job = ECS + "task-definition/written-campus-staging-offline-PetJob-abc:1"
        batch = "0123456789abcdef"
        def request(base=BASE, arn=job, lane="pet", mode="offline", token=batch):
            return stage.run_request(ACCOUNT, base, {"PetJob": arn}, lane, mode, token)
        req = request()
        self.assertEqual(req, request())
        self.assertEqual(req["clientToken"], "written-offline-pet-" + batch)
        self.assertEqual(req["count"], 1)
        self.assertFalse(req["enableExecuteCommand"])
        self.assertNotIn("overrides", req)
        self.assertEqual(req["networkConfiguration"]["awsvpcConfiguration"], dict(
            subnets=[BASE["Subnet0"], BASE["Subnet1"]], securityGroups=[BASE["Group"]], assignPublicIp="ENABLED"))
        for bad in (dict(base=dict(BASE, ArtUri=BASE["InferenceUri"])), dict(base=dict(BASE, Group="default")),
                    dict(base=dict(BASE, Subnet0=BASE["Subnet1"])), dict(base=dict(BASE, Cluster="pilot")),
                    dict(arn=job.replace(ACCOUNT, OTHER)), dict(arn=job.replace("Pet", "Origin")),
                    dict(mode="live"), dict(lane="pilot"), dict(token="any")):
            with self.assertRaises(ValueError):
                request(**bad)

    def test_only_stopped_matching_container_can_pass(self):
        ok = dict(name="pet", exitCode=0)

        def check(containers, status="STOPPED"):
            task = dict(taskArn="a", lastStatus=status, containers=containers)
            return stage.task_result({"tasks": [task]}, {"a": "pet"})

        self.assertEqual(check([ok], "RUNNING"), {})
        self.assertEqual(check([ok]), {"pet": True})
        for bad in ([], [ok, ok], [dict(ok, name="origin")], [dict(ok, exitCode=1)], [dict(name="pet")]):
            self.assertEqual(check(bad), {"pet": False})
        with self.assertRaises(ValueError):
            stage.task_result({"failures": ["missing"]}, {"a": "pet"})

    def test_describe_must_cover_exactly_the_requested_tasks(self):
        pending = {"a": "pet", "b": "origin"}
        a = dict(taskArn="a", lastStatus="STOPPED", containers=[dict(name="pet", exitCode=0)])
        b = dict(taskArn="b", lastStatus="RUNNING")
        self.assertEqual(stage.task_result({"tasks": [b, a]}, pending), {"pet": True})
        for invalid in ([a], [a, a], [a, a, b], [a, dict(b, taskArn="unrequested")]):
            with self.assertRaises(ValueError):
                stage.task_result({"tasks": invalid}, pending)

    def test_render_selected_live_lane_only_and_refuse_stale_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            argv = ["stage", "--account", ACCOUNT, "--out", tmp, "--digests", *DIGESTS]
            with patch("sys.argv", argv + ["--pet-secret-arn", SECRETS["pet"]]), \
                    patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                stage.main()
            argv += ["--live", "pet", "--pet-secret-arn", SECRETS["pet"]]
            with patch("sys.argv", argv), patch("sys.stdout", io.StringIO()) as stdout:
                stage.main()
                with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                    stage.main()
            digest = hashlib.sha256((out / "source.zip").read_bytes()).hexdigest()
            self.assertEqual(json.loads(stdout.getvalue())["tag"], "stage-" + digest[:16])
            self.assertEqual({p.stem for p in out.glob("*.json")}, {"base", "build", "offline", "live"})
            self.assertNotIn(SECRETS["pet"], (out / "offline.json").read_text())
            self.assertEqual(set(json.loads((out / "live.json").read_text())["Outputs"]), {"PetJob", "PetLogs"})
