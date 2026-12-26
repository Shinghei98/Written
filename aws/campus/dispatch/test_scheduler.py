"""Exercise the deployed scheduler source with no network or credentials."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

import scheduler


PROJECT = "a" * 20
HOST = PROJECT + ".supabase.co"
ACCOUNT = "us-east-1:123456789012"
ECS = "arn:aws:ecs:" + ACCOUNT
ENV = {"PROJECT": PROJECT, "CLUSTER": ECS + ":cluster/example",
       "GROUP": "sg-0123456789abcdef0", "SUBNETS": "subnet-12345678,subnet-12345679",
       "DISPATCH_SECRET": "arn:aws:secretsmanager:" + ACCOUNT + ":secret:example-abcdEf",
       "PET_TASK": ECS + ":task-definition/pet:1",
       "ORIGIN_TASK": ECS + ":task-definition/origin:2"}
SECRET = {"url": "https://" + HOST, "token": "b" * 64, "key": "sb_publishable_fixture"}


class ScheduledDispatch(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(scheduler.os.environ, ENV, clear=True))
        self.now = self.enterContext(patch.object(scheduler, "time", return_value=600))
        self.https = self.enterContext(patch.object(scheduler, "HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.read.return_value = b'{"pet":false,"origin":false}'
        self.secrets, self.ecs = Mock(), Mock()
        self.secrets.get_secret_value.return_value = {"SecretString": json.dumps(SECRET)}
        clients = {"secretsmanager": self.secrets, "ecs": self.ecs}
        self.sdk = Mock(side_effect=lambda name, **opts: clients[name])
        self.config = Mock()
        self.enterContext(patch.dict("sys.modules", {
            "boto3": SimpleNamespace(client=self.sdk),
            "botocore.config": SimpleNamespace(Config=self.config),
        }))
        self.ecs.list_tasks.return_value = {"taskArns": []}
        self.ecs.run_task.side_effect = lambda **p: dict(tasks=[dict(
            taskArn=ECS + ":task/example/1", clusterArn=p["cluster"], taskDefinitionArn=p["taskDefinition"])])

    def test_empty_health_check_and_credential_rotation(self):
        self.assertEqual(scheduler.handler({}, None), {"pet": "idle", "origin": "idle"})
        self.https.assert_called_once_with(HOST, timeout=6)
        self.conn.request.assert_called_once_with(
            "POST", "/rest/v1/rpc/written_sticker_dispatch",
            body=json.dumps({"p_token": SECRET["token"]}).encode(),
            headers={"apikey": SECRET["key"], "Content-Type": "application/json"})
        self.conn.close.assert_called_once()
        self.secrets.get_secret_value.assert_called_once_with(
            SecretId=ENV["DISPATCH_SECRET"], VersionStage="AWSCURRENT")
        self.secrets.get_secret_value.return_value = {"SecretString": json.dumps(dict(SECRET, token="d"*64))}
        scheduler.handler({"pet": True, "origin": True}, None)
        self.assertEqual(self.secrets.get_secret_value.call_count, 2)
        self.assertEqual(json.loads(self.conn.request.call_args.kwargs["body"]), {"p_token": "d"*64})
        self.assertEqual([c.args[0] for c in self.sdk.call_args_list], ["secretsmanager"] * 2)
        self.ecs.list_tasks.assert_not_called()
        self.ecs.run_task.assert_not_called()

    def test_event_cannot_set_target_and_each_lane_gets_at_most_one_task(self):
        self.reply.read.return_value = b'{"pet":true,"origin":true}'
        event = dict(ENV, time=0, CLUSTER="foreign", PET_TASK="other", count=100, overrides={"bad": True})
        self.assertEqual(scheduler.handler(event, None), {"pet": "started", "origin": "started"})
        self.config.assert_called_with(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1})
        self.assertEqual(self.ecs.list_tasks.call_args_list, [
            call(cluster=ENV["CLUSTER"], startedBy=f"written-stickers-{lane}") for lane in ("pet", "origin")])
        self.assertEqual(self.ecs.run_task.call_count, 2)
        for lane, invocation in zip(("pet", "origin"), self.ecs.run_task.call_args_list, strict=True):
            self.assertEqual(invocation, call(
                cluster=ENV["CLUSTER"], taskDefinition=ENV[lane.upper() + "_TASK"],
                networkConfiguration={"awsvpcConfiguration": dict(
                    securityGroups=[ENV["GROUP"]], subnets=ENV["SUBNETS"].split(","), assignPublicIp="ENABLED")},
                launchType="FARGATE", count=1, enableExecuteCommand=False,
                startedBy="written-stickers-" + lane, clientToken="written-stickers-" + lane + "-10"))

    def test_same_minute_redelivery_and_busy_lanes(self):
        self.reply.read.return_value = b'{"pet":true,"origin":false}'
        for t in [601, 659, 660]:
            self.now.return_value = t
            self.assertEqual(scheduler.handler({}, None), dict(pet="started", origin="idle"))
        a, b, c = self.ecs.run_task.call_args_list
        self.assertEqual(a, b)
        self.assertNotEqual(a.kwargs["clientToken"], c.kwargs["clientToken"])
        self.ecs.run_task.reset_mock()
        self.ecs.list_tasks.side_effect = [{"taskArns": ["pending"]}, {"taskArns": [], "nextToken": "more"}]
        self.reply.read.return_value = b'{"pet":true,"origin":true}'
        self.assertEqual(scheduler.handler({}, None), dict(pet="active", origin="active"))
        self.ecs.run_task.assert_not_called()

    def test_wrong_project_secret_and_invalid_settings_stop_before_http(self):
        for cfg in [dict(SECRET, url="https://foreign.invalid"), dict(SECRET, token="f"*63),
                    dict(SECRET, key="sb_secret_role"), dict(SECRET, extra=1)]:
            self.secrets.get_secret_value.return_value = {"SecretString": json.dumps(cfg)}
            with self.assertRaisesRegex(RuntimeError, "sticker-dispatch-check"):
                scheduler.handler({}, None)
        self.secrets.get_secret_value.reset_mock()
        for key, value in [("GROUP", "group"), ("SUBNETS", ""), ("SUBNETS", "subnet-12345678,subnet-12345678"),
                           ("PET_TASK", ENV["ORIGIN_TASK"]), ("PROJECT", "unknown"),
                           ("ORIGIN_TASK", ENV["ORIGIN_TASK"].replace("us-east-1", "us-west-2")),
                           ("DISPATCH_SECRET", "foreign"), ("PET_TASK", "pet:latest")]:
            with patch.dict(scheduler.os.environ, {key: value}), self.assertRaises(RuntimeError):
                scheduler.handler({}, None)
        self.secrets.get_secret_value.assert_not_called()
        self.https.assert_not_called()
        self.ecs.run_task.assert_not_called()

    def test_reject_redirects_privileged_data_and_nonboolean_responses(self):
        for status, body in [(302, b""), (401, b"private"), (200, b"[]"), (200, b"{"),
                             (200, b'{"pet":true}'), (200, b'{"pet":true,"origin":0}'),
                             (200, b'{"pet":true,"origin":true,"owner":"private"}'),
                             (200, b'{"pet":true,"origin":true}' + b" "*512)]:
            self.reply.status, self.reply.read.return_value = status, body
            with self.assertRaisesRegex(RuntimeError, "sticker-dispatch-check"):
                scheduler.handler({}, None)
        self.reply.read.assert_called_with(513)
        self.assertEqual(self.conn.close.call_count, 8)
        self.ecs.run_task.assert_not_called()

    def test_no_retry_or_leak_when_run_is_ambiguous(self):
        self.reply.read.return_value = b'{"pet":true,"origin":true}'
        valid = self.ecs.run_task.side_effect
        self.ecs.run_task.side_effect = [TimeoutError(SECRET["token"]), valid(
            cluster=ENV["CLUSTER"], taskDefinition=ENV["ORIGIN_TASK"])]
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err, \
                self.assertRaisesRegex(RuntimeError, "^sticker-dispatch-pet$"):
            scheduler.handler({}, None)
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        self.assertEqual(self.ecs.run_task.call_count, 2)
        self.assertNotIn(SECRET["token"], str(self.ecs.mock_calls))
        self.assertNotIn(SECRET["key"], str(self.ecs.mock_calls))

    def test_failed_mismatched_or_multiple_ecs_responses_are_errors(self):
        self.reply.read.return_value = b'{"pet":false,"origin":true}'
        task = dict(taskArn="task", taskDefinitionArn=ENV["ORIGIN_TASK"], clusterArn=ENV["CLUSTER"])
        self.ecs.run_task.side_effect = None
        for result in [{"tasks": []}, {"tasks": [task], "failures": [{}]}, {"tasks": [task, task]},
                       {"tasks": [dict(task, clusterArn="wrong")]}, {"tasks": [dict(task, taskDefinitionArn="wrong")]}]:
            self.ecs.run_task.return_value = result
            with self.assertRaisesRegex(RuntimeError, "^sticker-dispatch-origin$"):
                scheduler.handler({}, None)
        self.assertEqual(self.ecs.run_task.call_count, 5)
