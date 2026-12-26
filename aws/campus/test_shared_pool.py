"""Exercise both rendered Lambda handlers offline, including conditional write races."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from unittest import TestCase
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(HERE / d) for d in ("profile", "dispatch")] + sys.path):
    from test_release_profile import ALERT, TARGET, release
    from test_release_stickers import CONFIG, release_stickers


TARGETS = [(release, dict(TARGET, alert_topic=ALERT)), (release_stickers, CONFIG)]


class ClientError(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


class SharedDispatch(TestCase):
    def test_both_commands_require_explicit_arm_and_pool(self):
        for module, metadata in TARGETS:
            cmd = [sys.executable, "-B", module.__file__]
            for flags, data, valid in [
                (["--shared-pool"], metadata, False),
                (["--arm"], dict(metadata, shared_pool=True), False),
                (["--arm", "--shared-pool"], metadata, True),
            ]:
                proc = subprocess.run(cmd + flags, input=json.dumps(data), text=True,
                                      capture_output=True, timeout=20, env={"PATH": os.defpath})
                if valid:
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(json.loads(proc.stdout), module.render(**metadata, armed=True, shared_pool=True))
                else:
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertFalse(proc.stdout)
            for bad in (1, "true", None):
                with self.assertRaises(ValueError):
                    module.render(**metadata, armed=True, shared_pool=bad)
            with self.assertRaises(ValueError):
                module.render(**metadata, shared_pool=True)

    def test_one_table_one_key_one_write_grant_only_in_opt_in_mode(self):
        for module, metadata in TARGETS:
            closed = module.render(**metadata)["Resources"]
            normal = module.render(**metadata, armed=True)["Resources"]
            self.assertNotIn("DispatchLock", closed)
            self.assertNotIn("DispatchLock", normal)
            self.assertEqual(normal["Tick"]["Properties"]["ReservedConcurrentExecutions"], 1)
            r = module.render(**metadata, armed=True, shared_pool=True)["Resources"]
            self.assertEqual(r["Heartbeat"]["Properties"]["State"], "DISABLED")
            tick = r["Tick"]["Properties"]
            self.assertNotIn("ReservedConcurrentExecutions", tick)
            self.assertEqual(tick["Environment"]["Variables"]["DISPATCH_LOCK"], {"Ref": "DispatchLock"})
            tables = [k for k, v in r.items() if v["Type"] == "AWS::DynamoDB::Table"]
            self.assertEqual(tables, ["DispatchLock"])
            self.assertEqual(r["DispatchLock"]["Properties"]["BillingMode"], "PAY_PER_REQUEST")
            self.assertEqual(r["DispatchLock"]["Properties"]["KeySchema"], [{"AttributeName":"id","KeyType":"HASH"}])
            for name, role in r.items():
                if role["Type"] == "AWS::IAM::Role" and name != "Role":
                    self.assertEqual(role, normal[name])
            policy = r["Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
            self.assertEqual(policy[:-1], normal["Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"])
            self.assertEqual(policy[-1], {
                "Effect": "Allow", "Action": "dynamodb:PutItem",
                "Resource": {"Fn::GetAtt": ["DispatchLock", "Arn"]},
                "Condition": {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["tick"]},
                              "Null": {"dynamodb:LeadingKeys": "false"}}})

    def runtime(self, module, metadata):
        props = module.render(**metadata, armed=True, shared_pool=True)["Resources"]["Tick"]["Properties"]
        tick = ModuleType("index")
        exec(compile(props["Code"]["ZipFile"], "index.py", "exec"), tick.__dict__)
        self.assertEqual(props["Handler"], "index.serialized")
        self.enterContext(patch.dict(os.environ, {"DISPATCH_LOCK": "only-this-stack"}, clear=True))
        sdk = ModuleType("botocore.exceptions")
        sdk.ClientError = ClientError
        self.enterContext(patch.dict(sys.modules, {"botocore.exceptions": sdk}))
        tick.handler = Mock(return_value="started")
        tick.time = Mock(return_value=1000.5)
        tick.client = Mock()
        self.context = Mock()
        self.context.get_remaining_time_in_millis.return_value = 49501
        return tick

    def test_duplicate_cannot_enter_until_lifetime_and_margin_have_elapsed(self):
        for module, metadata in TARGETS:
            tick = self.runtime(module, metadata)
            expires = 0
            def write(**args):
                nonlocal expires
                now = int(args["ExpressionAttributeValues"][":now"]["N"])
                if expires > now:
                    raise ClientError("ConditionalCheckFailedException")
                expires = int(args["Item"]["busy_until"]["N"])
                return {"ResponseMetadata": {"HTTPStatusCode": 200}}
            put = tick.client.return_value.put_item
            put.side_effect = write
            event = {"id": "ignore", "user": "never-store"}
            self.assertEqual(tick.serialized(event, self.context), "started")
            tick.client.assert_called_once_with("dynamodb")
            put.assert_called_once_with(TableName="only-this-stack",
                Item={"id": {"S": "tick"}, "busy_until": {"N": "1056"}},
                ConditionExpression="attribute_not_exists(#id) OR #until <= :now",
                ExpressionAttributeNames={"#id": "id", "#until": "busy_until"},
                ExpressionAttributeValues={":now": {"N": "1000"}})
            for now in (1000.5, 1049.9, 1055.99):
                tick.time.return_value = now
                self.assertEqual(tick.serialized({}, self.context), "busy")
            tick.handler.assert_called_once_with(event, self.context)
            tick.time.return_value = 1056
            self.assertEqual(tick.serialized({}, self.context), "started")

    def test_unconfirmed_or_failed_write_and_invalid_clock_fail_closed(self):
        for module, metadata in TARGETS:
            tick = self.runtime(module, metadata)
            put = tick.client.return_value.put_item
            put.side_effect = [ClientError("AccessDeniedException"), TimeoutError("sensitive"), {},
                               {"ResponseMetadata": {"HTTPStatusCode": 503}}]
            for _ in range(4):
                with self.assertRaisesRegex(RuntimeError, "^dispatch-lock-failed$"):
                    tick.serialized({}, self.context)
            for invalid in (0, -1, True, None):
                self.context.get_remaining_time_in_millis.return_value = invalid
                with self.assertRaisesRegex(RuntimeError, "^dispatch-lock-failed$"):
                    tick.serialized({}, self.context)
            self.assertEqual(put.call_count, 4)
            tick.handler.assert_not_called()
