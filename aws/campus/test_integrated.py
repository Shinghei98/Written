"""The integration image is separate from all long-running workers and old stacks."""
from hashlib import sha256
from io import BytesIO
import json
import unittest
import zipfile

import integrated
import stacks
import stage
from test_stage import ACCOUNT, BASE, DIGESTS, ECS


class Integrated(unittest.TestCase):
    def test_exact_inputs_match_docker_context(self):
        rules = (stage.ROOT/"aws/campus/integration/Dockerfile.dockerignore").read_text().splitlines()
        self.assertIn("**", rules)
        source = integrated.source()
        with zipfile.ZipFile(BytesIO(source)) as zip_file:
            self.assertEqual(zip_file.namelist(), [x[1:] for x in rules if x.startswith("!")])
            self.assertIn("supabase/migrations/0548_sticker_art.sql", zip_file.namelist())
            for path in zip_file.namelist():
                self.assertFalse(path.startswith("/") or ".." in path.split("/") or "/.env" in path)
                self.assertFalse(path.endswith((".pem", ".key", ".p8", ".plist", ".mobileprovision")))
        checksum = sha256(source).hexdigest()
        resources = integrated.builder(ACCOUNT, checksum, 7)["Resources"]
        spec = json.loads(resources["Project"]["Properties"]["Source"]["BuildSpec"])
        commands = spec["phases"]["build"]["commands"]
        offline, = [cmd for cmd in commands if "docker run" in cmd]
        self.assertIn("--network none", offline)
        push, = [cmd for cmd in commands if "docker push" in cmd]
        self.assertIn("written-campus-staging/integration:stage-" + checksum[:16], push)
        self.assertLess(commands.index(offline), commands.index(push))
        self.assertNotIn("secret", json.dumps(resources["BuildRole"]).lower())

    def test_integration_container_has_no_external_access_tokens(self):
        for mode in ("offline", "bedrock"):
            resources = integrated.task(ACCOUNT, DIGESTS[0], mode)["Resources"]
            job = resources["Job"]["Properties"]
            self.assertEqual("TaskRoleArn" in job, mode == "bedrock")
            (container,) = job["ContainerDefinitions"]
            self.assertEqual(container["Command"], [mode])
            self.assertNotIn("Secrets", container)
            self.assertNotIn("Environment", container)
            self.assertEqual(container["Image"], stacks.registry(ACCOUNT, "integration") + "@" + DIGESTS[0])
            self.assertNotIn("secretsmanager", json.dumps(resources).lower())
        for mode, digest in (("live", DIGESTS[0]), ("offline", "latest")):
            with self.assertRaises(ValueError):
                integrated.task(ACCOUNT, digest, mode)

    def test_validate_task_before_launch(self):
        digest = DIGESTS[0]
        arn = ECS + "task-definition/written-campus-staging-integration-offline-Job-check:1"
        container = dict(name="integration", entryPoint=["python", "-B", "aws/campus/integration/rehearse.py"],
                         command=["offline"], image=stacks.registry(ACCOUNT, "integration") + "@" + digest,
                         user="65534:65534")

        def launch(definition, **overrides):
            actual = dict(containerDefinitions=[definition], status="ACTIVE", taskDefinitionArn=arn, **overrides)
            return integrated.request(ACCOUNT, BASE, dict(Job=arn), actual, digest, "offline", "a"*16)

        req = launch(container)
        self.assertEqual(req["count"], 1)
        self.assertNotIn("overrides", req)
        for changes in [dict(user="root"), dict(secrets=[{}]), dict(command=["bedrock"]), dict(image="latest"),
                        dict(entryPoint=["python", "tools/sticker_worker.py"]), dict(environment=[{}])]:
            with self.assertRaises(ValueError):
                launch(dict(container, **changes))
        with self.assertRaises(ValueError):
            launch(container, taskRoleArn="unexpected")
