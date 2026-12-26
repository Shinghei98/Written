"""Run the exact embedded dispatch code offline. No AWS credentials or networking."""
from base64 import urlsafe_b64encode
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from types import ModuleType, SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import dispatch_task


ACCOUNT = "123456789012"
ECS = f"arn:aws:ecs:us-east-1:{ACCOUNT}:"
ARN = f"arn:aws:iam::{ACCOUNT}:role/"
SECRET = f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/staging/profile/dispatch"
TARGET = dict(account=ACCOUNT, cluster=ECS+"cluster/test", group="sg-"+"1"*17,
              subnets=["subnet-"+x*17 for x in "ab"], project="a"*20, secret=SECRET+"-ABC123",
              task=ECS+"task-definition/profile:17", execution_role=ARN+"Pull", task_role=ARN+"Worker")
HOST = TARGET["project"]+".supabase.co"
CONFIG = dict(url="https://"+HOST, key="sb_publishable_fixture", token="b"*64)


def legacy(**claims):
    data = urlsafe_b64encode(json.dumps({"ref":TARGET["project"], "role":"anon", **claims}).encode())
    return "header." + data.decode().rstrip("=") + ".signature"


class Template(TestCase):
    def test_disabled_by_default_exact_roles_and_no_retries(self):
        stack = dispatch_task.template(**TARGET)
        self.assertEqual(set(stack["Outputs"]), {"Tick", "Rule", "Logs", "Role"})
        resources = {k: v["Properties"] for k, v in stack["Resources"].items()}
        self.assertEqual(resources["Heartbeat"]["State"], "DISABLED")
        self.assertEqual(resources["Heartbeat"]["ScheduleExpression"], "rate(1 minute)")
        self.assertEqual(resources["Heartbeat"]["Targets"][0]["RetryPolicy"]["MaximumRetryAttempts"], 0)
        self.assertEqual(resources["InvokeConfig"]["MaximumRetryAttempts"], 0)
        self.assertEqual(resources["Permit"]["SourceAccount"], ACCOUNT)
        self.assertEqual(resources["Permit"]["SourceArn"], {"Fn::GetAtt":["Heartbeat", "Arn"]})
        self.assertNotIn("ReservedConcurrentExecutions", resources["Tick"])
        self.assertEqual(resources["Logs"]["RetentionInDays"], 7)
        grants = resources["Role"]["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual(len(grants), 5)
        actions = {s["Action"]:s for s in grants if isinstance(s["Action"], str)}
        self.assertEqual(actions["ecs:RunTask"]["Resource"], TARGET["task"])
        for action in ("ecs:ListTasks", "ecs:RunTask"):
            self.assertEqual(actions[action]["Condition"], {"ArnEquals":{"ecs:cluster":TARGET["cluster"]}})
        self.assertEqual(actions["secretsmanager:GetSecretValue"]["Resource"], TARGET["secret"])
        self.assertEqual(actions["iam:PassRole"]["Resource"], [ARN+"Pull", ARN+"Worker"])
        self.assertEqual(actions["iam:PassRole"]["Condition"],
                         {"StringEquals":{"iam:PassedToService":"ecs-tasks.amazonaws.com"}})

    def test_optional_role_and_explicit_enable(self):
        resources = dispatch_task.template(**dict(TARGET, task_role=None, enabled=True, reserved=True,
                                                   secret=SECRET+"-a4ef0198-AbCD12"))["Resources"]
        self.assertEqual(resources["Heartbeat"]["Properties"]["State"], "ENABLED")
        self.assertEqual(resources["Tick"]["Properties"]["ReservedConcurrentExecutions"], 1)
        grants = resources["Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual(next(g for g in grants if g["Action"] == "iam:PassRole")["Resource"], [ARN+"Pull"])

    def test_reject_unpinned_and_cross_account_targets(self):
        for invalid in [dict(task=TARGET["task"][:-3]), dict(task=TARGET["task"]+"*"),
                        dict(cluster=TARGET["cluster"].replace(ACCOUNT, "0"*12)),
                        dict(execution_role=ARN+"*"), dict(task_role=ARN+"Pull"),
                        dict(task_role=ARN.replace(ACCOUNT, "0"*12)+"Worker"), dict(enabled="false"),
                        dict(secret=SECRET+"-other-121212"), dict(secret=TARGET["secret"].replace("dispatch","anon")),
                        dict(project="https://"+HOST), dict(subnets=TARGET["subnets"][:1]*2)]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                dispatch_task.template(**dict(TARGET, **invalid))


class Tick(TestCase):
    def setUp(self):
        function = dispatch_task.template(**TARGET)["Resources"]["Tick"]["Properties"]
        self.tick = ModuleType("index")
        exec(compile(function["Code"]["ZipFile"], "index.py", "exec"), self.tick.__dict__)
        self.env = function["Environment"]["Variables"]
        self.enterContext(patch.dict(self.tick.os.environ, self.env, clear=True))
        self.stdout = self.enterContext(redirect_stdout(StringIO()))
        self.stderr = self.enterContext(redirect_stderr(StringIO()))
        self.time = self.enterContext(patch.object(self.tick, "time", return_value=600))
        self.https = self.enterContext(patch.object(self.tick, "HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.read.return_value = b"true"
        self.secrets, self.ecs, self.config = Mock(), Mock(), Mock()
        self.secret = self.secrets.get_secret_value
        self.secret.return_value = {"SecretString": json.dumps(CONFIG)}
        self.ecs.list_tasks.return_value = {"taskArns":[]}
        self.ecs.run_task.return_value = {"tasks":[dict(taskArn=ECS+"task/test/1", clusterArn=TARGET["cluster"],
                                                       taskDefinitionArn=TARGET["task"])]}
        clients = dict(secretsmanager=self.secrets, ecs=self.ecs)
        self.sdk = Mock(side_effect=lambda name, **opts: clients[name])
        self.enterContext(patch.dict("sys.modules", {
            "boto3":SimpleNamespace(client=self.sdk), "botocore.config":SimpleNamespace(Config=self.config)}))

    def tearDown(self):
        self.assertEqual(self.stderr.getvalue(), "")
        self.assertTrue(set(self.stdout.getvalue().splitlines()) <= {"idle","active","started"})

    def test_empty_demand_rotates_key_without_launch(self):
        self.reply.read.return_value = b"false"
        self.assertEqual(self.tick.handler({"start":True},None), "idle")
        self.secret.assert_called_once_with(SecretId=TARGET["secret"], VersionStage="AWSCURRENT")
        self.https.assert_called_once_with(HOST, timeout=6)
        self.conn.request.assert_called_once_with("POST", "/rest/v1/rpc/written_profile_dispatch",
            body=json.dumps({"p_token": CONFIG["token"]}).encode(),
            headers={"apikey":CONFIG["key"], "Content-Type":"application/json"})
        self.conn.close.assert_called_once()
        rotated = dict(CONFIG, key=legacy(), token="0"*64)
        self.secret.return_value = {"SecretString":json.dumps(rotated)}
        self.assertEqual(self.tick.handler({},None), "idle")
        self.assertEqual(self.conn.request.call_args.kwargs["headers"]["apikey"], rotated["key"])
        self.assertEqual(json.loads(self.conn.request.call_args.kwargs["body"]), {"p_token":rotated["token"]})
        self.assertEqual([c.args[0] for c in self.sdk.call_args_list], ["ecs", "secretsmanager"]*2)
        self.ecs.run_task.assert_not_called()

    def test_event_cannot_override_task_and_redelivery_deduplicates(self):
        for moment in (601,659,660):
            self.time.return_value = moment
            self.assertEqual(self.tick.handler({"task":"other","count":9,"time":123,"overrides":{}},None),"started")
        self.ecs.list_tasks.assert_called_with(cluster=TARGET["cluster"],startedBy="written-profile")
        self.config.assert_called_with(connect_timeout=3, read_timeout=5, retries={"total_max_attempts":1},
                                       ignore_configured_endpoint_urls=True)
        a,b,c = self.ecs.run_task.call_args_list
        self.assertEqual(a,b)
        self.assertNotEqual(a.kwargs["clientToken"],c.kwargs["clientToken"])
        self.assertEqual(c.kwargs, dict(cluster=TARGET["cluster"],taskDefinition=TARGET["task"],
            count=1, launchType="FARGATE", enableExecuteCommand=False, startedBy="written-profile",
            clientToken="written-profile-11",networkConfiguration={"awsvpcConfiguration":{
                "subnets":TARGET["subnets"],"securityGroups":[TARGET["group"]],"assignPublicIp":"ENABLED"}}))

    def test_running_or_partial_listing_consumes_slot(self):
        for listing in ({"taskArns":["pending"]},{"taskArns":[],"nextToken":"more"}):
            self.ecs.list_tasks.return_value = listing
            self.assertEqual(self.tick.handler({},None),"active")
        self.secret.assert_not_called()
        self.https.assert_not_called()
        self.ecs.run_task.assert_not_called()

    def deny(self):
        with self.assertRaisesRegex(RuntimeError, "^profile-dispatch-failed$"):
            self.tick.handler({},None)

    def test_project_mismatch_or_privileged_key_never_reaches_http(self):
        for bad in [dict(url="https://other.invalid"),dict(token="0"*63),dict(key="sb_secret_invalid"),
                    dict(key=legacy(role="service_role")),dict(key=legacy(ref="b"*20)),
                    dict(key=legacy(sub="user")),dict(key=legacy(role="authenticated")),dict(extra=True)]:
            self.secret.return_value = {"SecretString": json.dumps(dict(CONFIG, **bad))}
            self.deny()
        self.https.assert_not_called()
        self.secret.reset_mock()
        with patch.dict(self.tick.os.environ, PROFILE_TASK=TARGET["task"][:-3]):
            self.deny()
        self.secret.assert_not_called()

    def test_untrusted_or_failed_demand_never_launches(self):
        for bad in (b"1", b'"true"', b'{"due":true}', b"true"*30, b"[true]", b"null"):
            self.reply.read.return_value = bad
            self.deny()
        self.reply.read.return_value = b"true"
        for code in (307,401,429,503):
            self.reply.status = code
            self.deny()
        self.secret.side_effect = RuntimeError("Private " + CONFIG["token"])
        self.deny()
        self.ecs.run_task.assert_not_called()

    def test_malformed_task_list_and_partial_ecs_failures(self):
        self.ecs.list_tasks.return_value = {"taskArns":None}
        self.deny()
        self.ecs.run_task.assert_not_called()
        self.ecs.list_tasks.return_value = {"taskArns":[]}
        for result in ({"tasks":[]}, {"tasks":[dict(taskArn="wrong")]},
                       dict(self.ecs.run_task.return_value, failures=[{"reason":"private"}])):
            self.ecs.run_task.return_value = result
            self.deny()
        self.assertEqual(self.ecs.run_task.call_count,3)
