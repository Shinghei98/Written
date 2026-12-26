"""Offline rendering and launch checks for the two independent sticker lanes."""
import json
import unittest

import stacks
import sticker_tasks as stickers
from test_stage import ACCOUNT, BASE, ECS, OTHER, SECRETS

JOB = "01234567-89ab-4cde-8abc-0123456789ab"
BATCH = "abc1234567890000"
DIGEST = stickers.DIGEST


def settings(lane, live=False):
    secret = (f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/staging/"
              f"sticker-{lane}-0123456789ab4cde-AbC123")
    return dict(lane=lane, project="p" * 20, job=JOB, secret=secret, vpc="vpc-0123456789abcdef0",
                artist=SECRETS[lane] if live else None)


def deployed(config):
    """The ECS DescribeTaskDefinition response uses lower camel case and resolved references."""
    stack = stacks.PREFIX + "-stickers-" + config["lane"]
    out = dict(Job=ECS + "task-definition/" + stack + "-Job-AbCd:3",
               Logs=stack + "-Logs-AAA", Group="sg-0123456789abcdef0")
    props = stickers.task(ACCOUNT, DIGEST, **config)["Resources"]["Job"]["Properties"]
    c, = props["ContainerDefinitions"]
    definition = dict(taskDefinitionArn=out["Job"], status="ACTIVE", networkMode="awsvpc",
                      cpu="1024", memory="2048", requiresCompatibilities=["FARGATE"], volumes=[],
                      executionRoleArn=f"arn:aws:iam::{ACCOUNT}:role/{stack}-Pull-xyz",
                      containerDefinitions=[dict(
                          image=c["Image"], command=c["Command"], name="integration", user="65534:65534",
                          essential=True, entryPoint=["python", "-B", "-c"],
                          linuxParameters={"capabilities": {"drop": ["ALL"]}},
                          environment=[dict(name=e["Name"], value=e["Value"]) for e in reversed(c["Environment"])],
                          secrets=[dict(name=s["Name"], valueFrom=s["ValueFrom"]) for s in reversed(c["Secrets"])],
                          logConfiguration=dict(logDriver="awslogs", options={
                              "awslogs-group": out["Logs"], "awslogs-region": "us-east-1",
                              "awslogs-stream-prefix": "check"}))])
    return out, definition


class StickerTasks(unittest.TestCase):
    def test_pet_recheck_requires_the_exact_hosted_live_pet_definition(self):
        version = "pet-recheck-v1"
        cfg = dict(settings("pet", True), controls=version)
        out, actual = deployed(cfg)
        stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **cfg)
        c, = actual["containerDefinitions"]
        marker, = [e for e in c["environment"] if e["name"] == "WRITTEN_TEST_CONTROLS"]
        self.assertEqual(marker["value"], version)
        for invalid in (settings("pet"), settings("origin", True), dict(settings("pet", True), s3=True),
                        dict(settings("pet"), s3=True, proof=True)):
            with self.subTest(config=invalid), self.assertRaises(ValueError):
                stickers.task(ACCOUNT, DIGEST, controls=version, **invalid)
        with self.assertRaises(ValueError):
            stickers.task(ACCOUNT, DIGEST, controls="pet-recheck-v2", **settings("pet", True))
        marker["value"] = "pet-recheck-v2"
        with self.assertRaises(ValueError):
            stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **cfg)
        c["environment"].remove(marker)
        with self.assertRaises(ValueError):
            stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **cfg)

    def test_city_controls_are_bound_to_the_hosted_live_origin_task(self):
        cfg = dict(settings("origin", True), controls=True)
        out, actual = deployed(cfg)
        stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **cfg)
        c, = actual["containerDefinitions"]
        marker, = [e for e in c["environment"] if e["name"] == "WRITTEN_TEST_CONTROLS"]
        self.assertEqual(marker["value"], "city-v1")
        for invalid in (settings("pet", True), settings("origin"), dict(settings("origin", True), s3=True),
                        dict(settings("origin"), s3=True, proof=True)):
            with self.subTest(config=invalid), self.assertRaisesRegex(ValueError, "hosted live city"):
                stickers.task(ACCOUNT, DIGEST, controls=True, **invalid)
        with self.assertRaises(ValueError):
            stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **settings("origin", True))
        marker["value"] = "city-v2"
        with self.assertRaises(ValueError):
            stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **cfg)

    def test_proof_task_never_gets_model_or_database_access(self):
        config = dict(settings("origin"), s3=True, proof=True)
        out, actual = deployed(config)
        stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **config)
        c, = actual["containerDefinitions"]
        self.assertEqual([x["name"] for x in c["secrets"]], ["WRITTEN_TEST_OUTPUTS"])
        self.assertEqual(c["command"], [stickers.command(s3=True, proof=True)])
        self.assertNotIn("run_lane(", c["command"][0])
        with self.assertRaises(ValueError):
            stickers.task(ACCOUNT, DIGEST, **dict(config, artist=SECRETS["origin"]))
        with self.assertRaises(ValueError):
            stickers.task(ACCOUNT, DIGEST, **dict(config, s3=False))

    def test_https_only_delivery_has_no_remote_database_and_checks_target(self):
        from urllib.parse import urlencode
        config = dict(settings("pet", True), s3=True)
        out, actual = deployed(config)
        req = stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **config)
        self.assertEqual(req["count"], 1)
        c, = actual["containerDefinitions"]
        self.assertEqual({x["name"] for x in c["secrets"]}, {"WRITTEN_TEST_OUTPUTS", "WRITTEN_PET_API_KEY"})
        self.assertNotIn("WRITTEN_TEST_HOST", [x["name"] for x in c["environment"]])
        resources = stickers.task(ACCOUNT, DIGEST, **config)["Resources"]
        rule, = resources["Network"]["Properties"]["SecurityGroupEgress"]
        self.assertEqual((rule["FromPort"], rule["ToPort"]), (443, 443))
        code = (stickers.HOSTED / "sticker_s3.py").read_text()
        scope = {}
        exec(compile(code, "<delivery>", "exec"), scope)
        target = scope["_write_target"]
        host = "written-sticker-test-" + "1" * 32 + ".s3.us-east-1.amazonaws.com"
        url = "https://" + host + "/pet/claim?" + urlencode({
            "X-Amz-SignedHeaders": "host;if-none-match", "X-Amz-Expires": "900"})
        self.assertEqual(target(url, "pet", "claim")[0], host)
        for bad in [url.replace("https:", "http:"), url.replace("pet", "origin"),
                    url.replace("900","1800"), url.replace(host, host+".invalid"),
                    url.replace("if-none-match","other")]:
            with self.assertRaises(ValueError):
                target(bad, "pet", "claim")

    def test_script_image_secret_grants_environment_and_egress(self):
        hosted = stickers.HOSTED
        self.assertEqual(DIGEST, json.loads((hosted / "verified.json").read_text())["digest"])
        code = (hosted / "sticker_lane.py").read_text() + "\n" + (hosted / "sticker_job.py").read_text()
        for lane in ("pet", "origin"):
            for live in (False, True):
                with self.subTest(lane=lane, live=live):
                    cfg = settings(lane, live)
                    doc = stickers.task(ACCOUNT, DIGEST, **cfg)
                    self.assertEqual(set(doc["Outputs"]), {"Logs", "Job", "Group"})
                    resources = doc["Resources"]
                    self.assertEqual(set(resources), {"Logs", "Job", "Network", "Pull"})
                    job = resources["Job"]["Properties"]
                    self.assertNotIn("TaskRoleArn", job)
                    self.assertEqual(job["ExecutionRoleArn"], stacks.att("Pull"))
                    c, = job["ContainerDefinitions"]
                    self.assertEqual(c["Image"], stacks.registry(ACCOUNT, "integration") + "@" + DIGEST)
                    prefix = stickers.artist_source(lane) if live else ""
                    self.assertEqual(c["EntryPoint"] + c["Command"], ["python", "-B", "-c", prefix + code])
                    self.assertEqual(c["Name"], "integration")
                    env = {"WRITTEN_TEST_HOST": "aws-0-us-east-1.pooler.supabase.com",
                           "WRITTEN_TEST_JOB": JOB, "WRITTEN_TEST_PROJECT": "p" * 20,
                           "WRITTEN_TEST_LANE": lane, "WRITTEN_TEST_MODE": "live" if live else "fixture"}
                    self.assertCountEqual(c["Environment"], [dict(Name=k, Value=v) for k, v in env.items()])
                    keys = {"WRITTEN_TEST_PASSWORD": cfg["secret"]}
                    if live:
                        keys[f"WRITTEN_{lane.upper()}_API_KEY"] = SECRETS[lane]
                    self.assertCountEqual(c["Secrets"], [dict(Name=k, ValueFrom=v) for k, v in keys.items()])
                    policy, = resources["Pull"]["Properties"]["Policies"]
                    self.assertCountEqual([s for s in policy["PolicyDocument"]["Statement"]
                                           if "secretsmanager" in str(s["Action"])],
                                          [stacks.allow("secretsmanager:GetSecretValue", v) for v in keys.values()])
                    group = resources["Network"]["Properties"]
                    self.assertEqual(group["VpcId"], cfg["vpc"])
                    self.assertFalse(group.get("SecurityGroupIngress"))
                    self.assertCountEqual(group["SecurityGroupEgress"], [
                        dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0") for p in (443, 5432)])

    def test_reject_cross_job_project_lane_or_secret(self):
        cfg = settings("pet", True)
        for changes in [
            dict(digest="sha256:" + "a"*64), dict(project="p"*19), dict(project="P"*20),
            dict(vpc="vpc-123"), dict(lane="origin"), dict(lane="other"), dict(job=JOB.upper()),
            dict(job=JOB.replace("01234567", "99999999")), dict(job="not-a-job"),
            dict(job=JOB.replace("4cde", "3cde"), secret=cfg["secret"].replace("4cde", "3cde")),
            dict(secret=cfg["secret"][:-1]), dict(secret=cfg["secret"].replace(ACCOUNT, OTHER)),
            dict(secret=cfg["secret"].replace("staging", "pilot")), dict(secret=settings("origin")["secret"]),
            dict(artist=""), dict(artist=SECRETS["origin"]), dict(artist=SECRETS["pet"] + "*"),
            dict(artist=SECRETS["pet"].replace("us-east-1", "us-west-1")), dict(artist=cfg["secret"]),
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                stickers.task(ACCOUNT, **{"digest": DIGEST, **cfg, **changes})

    def test_run_one_without_overrides_in_task_group(self):
        for lane in ("pet", "origin"):
            for live in (False, True):
                cfg = settings(lane, live)
                out, actual = deployed(cfg)
                req = stickers.request(ACCOUNT, BASE, out, actual, DIGEST, BATCH, **cfg)
                self.assertEqual(req["taskDefinition"], out["Job"])
                self.assertEqual(req["cluster"], BASE["Cluster"])
                self.assertEqual(req["count"], 1)
                self.assertEqual(req["launchType"], "FARGATE")
                self.assertNotIn("overrides", req)
                self.assertFalse(req["enableExecuteCommand"])
                self.assertEqual(req["networkConfiguration"]["awsvpcConfiguration"],
                                 dict(subnets=[BASE["Subnet0"], BASE["Subnet1"]],
                                      securityGroups=[out["Group"]], assignPublicIp="ENABLED"))

    def test_reject_runtime_substitutions(self):
        cfg = settings("origin", True)
        out, actual = deployed(cfg)
        c, = actual["containerDefinitions"]

        def reject(outputs=out, definition=actual, batch=BATCH, config=cfg):
            with self.assertRaises(ValueError):
                stickers.request(ACCOUNT, BASE, outputs, definition, DIGEST, batch, **config)

        reject(batch="new")
        reject(outputs=dict(out, Group=BASE["Group"]))
        reject(outputs=dict(out, Logs="substituted"))
        reject(config=settings("origin"))
        foreign = out["Job"].replace("-origin-", "-pet-")
        reject(outputs=dict(out, Job=foreign), definition=dict(actual, taskDefinitionArn=foreign))
        for changes in [dict(status="INACTIVE"), dict(executionRoleArn="unverified"),
                        dict(taskRoleArn="unexpected"), dict(networkMode="bridge"),
                        dict(containerDefinitions=[c, c]), dict(volumes=[{}])]:
            reject(definition=dict(actual, **changes))
        for changes in [
            dict(user="root"), dict(name="other"), dict(image="latest"), dict(command=["other"]),
            dict(privileged=True), dict(entryPoint=["sh"]), dict(environmentFiles=[{}]),
            dict(environment=c["environment"] + c["environment"][:1]), dict(secrets=[]),
            dict(secrets=[dict(c["secrets"][0], valueFrom=SECRETS["pet"]), c["secrets"][1]]),
            dict(linuxParameters={"capabilities": {"add": ["SYS_PTRACE"], "drop": ["ALL"]}}),
            dict(mountPoints=[{}]), dict(logConfiguration=dict(c["logConfiguration"], secretOptions=[{}])),
        ]:
            reject(definition=dict(actual, containerDefinitions=[dict(c, **changes)]))
