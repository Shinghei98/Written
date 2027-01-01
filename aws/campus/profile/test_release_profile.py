"""Offline pilot template and exact embedded Lambda regression checks."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from unittest import TestCase
from unittest.mock import Mock, patch

import release_profile as release


ACCOUNT = "111122223333"
ECS = f"arn:aws:ecs:us-east-1:{ACCOUNT}:"
BASE = f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/pilot/profile/"
SECRETS = {name: BASE + name + "-aBc123" for name in ("password", "anon", "dispatch")}
IMAGE = f"{ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com/written-campus-pilot/profile@sha256:" + "b"*64
ALERT = f"arn:aws:sns:us-east-1:{ACCOUNT}:written-pilot-profile-alerts"
TARGET = dict(account=ACCOUNT, project=release.PILOT_PROJECT, vpc="vpc-"+"1"*17, image=IMAGE,
              subnets=["subnet-"+x*17 for x in "ab"], secrets=SECRETS)
CLUSTER = ECS + "cluster/" + release.FAMILY
TASK = ECS + "task-definition/" + release.FAMILY + ":8"
ARMED = dict(TARGET, armed=True, alert_topic=ALERT)
NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


def properties(target):
    return {k: v["Properties"] for k, v in release.render(**target)["Resources"].items()}


def student_target():
    secrets = {k:BASE.replace("/pilot/","/student/")+k+"-aBc123"
               for k in (*SECRETS,"openai_project","openai_api_key")}
    return dict(TARGET, image=IMAGE.replace("pilot","student"),
                student_sol=True, pool_id=EVENT, secrets=secrets)


class Template(TestCase):
    def test_student_sol_is_explicit_event_scoped_and_uses_only_injected_secrets(self):
        target = student_target()
        secrets = target["secrets"]
        for invalid in (dict(nova=True),dict(student_sol=False),dict(student_sol=1),
                        dict(pool_id=None),dict(secrets=SECRETS),dict(project="s"*20),
                        dict(project=release.profile_dispatch.REPLAY_PROJECT),dict(image=IMAGE),
                        dict(pooler="invalid"),dict(armed=True,alert_topic=ALERT),
                        dict(secrets=dict(secrets,openai_api_key="raw-key"))):
            with self.assertRaises(ValueError):
                properties(dict(target, **invalid))
        for binding in [target, dict(target, armed=True, alert_topic=ALERT.replace("pilot","student"))]:
            res = properties(binding)
            task, = res["Task"]["ContainerDefinitions"]
            env = {item["Name"]:item["Value"] for item in task["Environment"]}
            refs = {item["Name"]:item["ValueFrom"] for item in task["Secrets"]}
            self.assertEqual(env["WRITTEN_PROFILE_MODE"], "campus-us-sol-breadth")
            self.assertEqual(env["WRITTEN_STUDENT_SOL"], "breadth-v1")
            self.assertEqual(env["WRITTEN_STUDENT_CLAIM_REFS"], "1")
            self.assertEqual(env["WRITTEN_STUDENT_LUNA_WORKERS"], "4")
            self.assertEqual(env["WRITTEN_PROFILE_POOL_ID"], EVENT)
            self.assertEqual(env["WRITTEN_PROFILE_REF"], target["project"])
            self.assertEqual(env["WRITTEN_PROFILE_STUDENT_PROJECT"], target["project"])
            self.assertEqual(env["WRITTEN_PROFILE_STUDENT_SCHEMA"], "student_private")
            self.assertEqual(res["Task"]["Family"], release.profile_dispatch.STUDENT_FAMILY)
            self.assertEqual(res["Cluster"]["ClusterName"], res["Task"]["Family"])
            if binding.get("armed"):
                dispatch = dict(res["Tick"]["Environment"]["Variables"],AWS_REGION="us-east-1",
                                CLUSTER=CLUSTER.replace("pilot","student"),GROUP="sg-12345678",
                                PROFILE_TASK=TASK.replace("pilot","student"))
                self.assertEqual(release.profile_dispatch.settings(dispatch)[0],target["project"])
                for override in (dict(CLUSTER=CLUSTER),dict(PROFILE_TASK=TASK),dict(PROJECT="s"*20)):
                    with self.assertRaises(ValueError):
                        release.profile_dispatch.settings(dict(dispatch,**override))
            self.assertNotIn("Policies", res["Worker"])
            self.assertEqual(res["Heartbeat"]["State"], "DISABLED")
            self.assertNotRegex(json.dumps(res), "bedrock:Invoke|servicequotas:|ADMIN_KEY")
            self.assertEqual("Policies" in res["Pull"], binding.get("armed",False))
            for key in ("openai_project","openai_api_key"):
                self.assertEqual(refs["WRITTEN_PROFILE_"+key.upper()], secrets[key])
                self.assertNotIn(secrets[key], json.dumps([env,res["Tick"]]))

    def test_student_warm_tick_launches_once_through_the_event_lock(self):
        binding = dict(student_target(), armed=True, shared_pool=True, max_minutes=60,
                       alert_topic=ALERT.replace("pilot", "student"))
        resources = properties(binding)
        definition = resources["Tick"]
        self.assertEqual(definition["Handler"], "index.serialized")
        tick = ModuleType("index")
        exec(compile(definition["Code"]["ZipFile"], "index.py", "exec"), tick.__dict__)
        cluster, task = (s.replace("pilot", "student") for s in (CLUSTER, TASK))
        env = dict(definition["Environment"]["Variables"], AWS_REGION="us-east-1",
                   CLUSTER=cluster, PROFILE_TASK=task, GROUP="sg-"+"a"*17, DISPATCH_LOCK="test-lock")
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(tick, "time", return_value=NOW.timestamp()))
        family = resources["Task"]["Family"]
        warm = dict(worker(1), startedBy=family, clusterArn=cluster, taskDefinitionArn=task,
                    taskArn=ECS+"task/"+family+"/"+"a"*32)
        ecs, lock, secrets = Mock(), Mock(), Mock()
        ecs.list_tasks.side_effect = [{"taskArns":[]}, {"taskArns":[warm["taskArn"]]}]
        ecs.run_task.return_value = {"tasks":[warm]}
        ecs.describe_tasks.return_value = {"tasks":[warm]}
        secrets.get_secret_value.return_value = {"SecretString":json.dumps({
            "url":"https://"+binding["project"]+".supabase.co",
            "key":"sb_publishable_fixture", "token":"f"*64})}
        tick.client = {"ecs":ecs, "dynamodb":lock, "secretsmanager":secrets}.__getitem__
        class Busy(Exception):
            response = {"Error":{"Code":"ConditionalCheckFailedException"}}
        exceptions = ModuleType("botocore.exceptions")
        exceptions.ClientError = Busy
        self.enterContext(patch.dict(sys.modules, {"botocore.exceptions":exceptions}))
        success = {"ResponseMetadata":{"HTTPStatusCode":200}}
        lock.put_item.side_effect = [success, Busy(), success]
        context = Mock()
        context.get_remaining_time_in_millis.return_value = 49_000
        conn = self.enterContext(patch.object(tick, "HTTPSConnection")).return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.side_effect = [b"1", b"0"]
        self.assertEqual(tick.serialized({}, context), "started")
        self.assertEqual(tick.serialized({}, context), "busy")
        self.assertEqual(tick.serialized({}, context), "active")
        self.assertEqual(conn.request.call_count, 2)
        for active, rpc in enumerate(conn.request.call_args_list):
            self.assertEqual(rpc.args, ("POST","/rest/v1/rpc/student_written_profile_pool_dispatch"))
            self.assertEqual(json.loads(rpc.kwargs["body"]),
                             dict(p_token="f"*64, p_event=EVENT, p_active=active, p_capacity=1))
        ecs.run_task.assert_called_once()
        launch = ecs.run_task.call_args.kwargs
        self.assertEqual((launch["startedBy"], launch["taskDefinition"], launch["count"]), (family,task,1))
        self.assertFalse(launch["enableExecuteCommand"])
        self.assertNotIn("overrides", launch)

    def test_no_launch_or_model_permissions_by_default(self):
        res = properties(TARGET)
        self.assertNotIn("Permit", res)
        self.assertNotIn("ReservedConcurrentExecutions", res["Tick"])
        self.assertNotIn("Policies", res["Worker"])
        self.assertNotIn("Policies", res["Pull"])
        self.assertEqual(res["Heartbeat"]["State"], "DISABLED")
        self.assertEqual(res["Tick"]["Environment"]["Variables"]["PROFILE_TARGET"], "disabled")
        for action in ("bedrock:Invoke", "iam:PassRole", "ecs:RunTask", "secretsmanager:GetSecretValue",
                       "lambda:InvokeFunction", "events:EnableRule"):
            self.assertNotIn(action, json.dumps(res))

    def test_only_cli_arm_adds_the_grants(self):
        cmd = [sys.executable, "-B", str(Path(release.__file__))]
        metadata = json.dumps(dict(TARGET, alert_topic=ALERT))
        for args in ([], ["--arm"]):
            result = subprocess.run(cmd + args, input=metadata, text=True, capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), release.render(**json.loads(metadata), armed=bool(args)))
        result = subprocess.run(cmd, input=json.dumps(ARMED), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(SECRETS["password"], result.stderr)

    def test_nova_route_does_not_arm_runtime_or_enable_schedule(self):
        res = properties(dict(TARGET, nova=True))
        task, = res["Task"]["ContainerDefinitions"]
        env = {e["Name"]: e["Value"] for e in task["Environment"]}
        self.assertEqual(env["WRITTEN_PROFILE_MODE"], "campus-us-nova-pro")
        self.assertEqual(res["Heartbeat"]["State"], "DISABLED")
        self.assertEqual(res["Tick"]["Environment"]["Variables"]["PROFILE_TARGET"], "disabled")
        self.assertNotIn("Permit", res)
        self.assertNotIn("Policies", res["Worker"])
        self.assertNotIn("Policies", res["Pull"])
        self.assertNotRegex(json.dumps(res), "bedrock:Invoke|iam:PassRole|ecs:RunTask|GetSecretValue")
        self.assertEqual(release.render(**TARGET), release.render(**TARGET, nova=False))
        for invalid in ("false", 1, None):
            with self.assertRaises(ValueError):
                properties(dict(TARGET, nova=invalid))

    def test_nova_iam_scoped_to_one_profile_and_three_destinations(self):
        res = properties(dict(ARMED, nova=True))
        profile = f"arn:aws:bedrock:us-east-1:{ACCOUNT}:inference-profile/us.amazon.nova-pro-v1:0"
        destinations = [f"arn:aws:bedrock:{r}::foundation-model/amazon.nova-pro-v1:0"
                        for r in ("us-east-1", "us-east-2", "us-west-2")]
        policy, = res["Worker"]["Policies"]
        self.assertEqual(policy["PolicyDocument"]["Statement"], [
            dict(Effect="Allow", Action="bedrock:InvokeModel", Resource=profile),
            dict(Effect="Allow", Action="bedrock:InvokeModel", Resource=destinations,
                 Condition={"ArnEquals": {"bedrock:InferenceProfileArn": profile}}),
            dict(Effect="Allow", Action="servicequotas:GetServiceQuota", Resource="*"),
        ])
        self.assertNotIn("bedrock:", json.dumps([res["Role"], res["Pull"]]))
        self.assertEqual(res["Heartbeat"]["State"], "DISABLED")
        self.assertNotIn("WRITTEN_PROFILE_REPLAY", json.dumps(res))

    def test_nova_requires_explicit_cli_switch(self):
        cmd = [sys.executable, "-B", str(Path(release.__file__))]
        for armed in (False, True):
            args = ["--nova"] + (["--arm"] if armed else [])
            metadata = dict(TARGET, alert_topic=ALERT)
            result = subprocess.run(cmd + args, input=json.dumps(metadata),
                                    text=True, capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), release.render(**metadata, nova=True, armed=armed))
        hidden = subprocess.run(cmd, input=json.dumps(dict(TARGET, nova=True)),
                                capture_output=True, text=True)
        self.assertNotEqual(hidden.returncode, 0)
        self.assertNotIn(SECRETS["password"], hidden.stderr)

    def test_us_only_one_shot_worker_and_isolated_iam(self):
        res = properties(ARMED)
        self.assertNotIn("WRITTEN_STUDENT_LUNA_WORKERS", json.dumps(res))
        self.assertNotIn("WRITTEN_STUDENT_CLAIM_REFS", json.dumps(res))
        self.assertEqual(res["Heartbeat"]["State"], "DISABLED")
        self.assertEqual(res["Tick"]["ReservedConcurrentExecutions"], 1)
        self.assertEqual(res["Permit"]["SourceArn"], {"Fn::GetAtt": ["Heartbeat", "Arn"]})
        self.assertEqual(res["Permit"]["SourceAccount"], ACCOUNT)
        self.assertEqual(res["Cluster"]["ClusterName"], release.FAMILY)
        self.assertEqual(res["Task"]["Family"], release.FAMILY)
        self.assertNotIn("SecurityGroupIngress", res["Group"])
        self.assertEqual([r["ToPort"] for r in res["Group"]["SecurityGroupEgress"]], [443, 6543])
        task, = res["Task"]["ContainerDefinitions"]
        self.assertEqual(task["Image"], IMAGE)
        self.assertEqual(task["EntryPoint"], ["/usr/bin/timeout", "--kill-after=110s", "45m",
                                              "python", "-B", "aws/campus/profile/profile_worker.py"])
        self.assertNotIn("Command", task)
        self.assertEqual({e["Name"]:e["Value"] for e in task["Environment"]},
            dict(WRITTEN_PROFILE_MODE="campus-us-sol61", WRITTEN_PROFILE_REF=release.PILOT_PROJECT,
                 WRITTEN_PROFILE_POOLER="aws-0-us-east-1.pooler.supabase.com"))
        self.assertNotIn("WRITTEN_PROFILE_REPLAY", json.dumps(res))
        self.assertEqual({e["ValueFrom"] for e in task["Secrets"]}, {SECRETS["password"], SECRETS["anon"]})
        self.assertNotIn(SECRETS["dispatch"], json.dumps([task, res["Worker"], res["Pull"]]))
        self.assertNotIn(SECRETS["password"], json.dumps([res["Tick"], res["Role"]]))
        self.assertNotRegex(json.dumps(res["Worker"]), "6[.]2|global[.]|bedrock-mantle|GetSecretValue")
        self.assertIn("us.openai.gpt-6.1-sol", json.dumps(res["Worker"]))
        self.assertIn("us.openai.gpt-6-luna", json.dumps(res["Worker"]))
        self.assertNotIn("bedrock:", json.dumps(res["Pull"]))
        rules = res["Role"]["Policies"][0]["PolicyDocument"]["Statement"]
        launch, = [r for r in rules if r["Action"] == "ecs:RunTask"]
        self.assertEqual(launch["Resource"], {"Ref":"Task"})
        self.assertEqual(launch["Condition"]["ArnEquals"]["ecs:cluster"], {"Fn::GetAtt":["Cluster","Arn"]})
        cleanup, = [r for r in rules if "ecs:StopTask" in r["Action"]]
        self.assertEqual(cleanup["Resource"], ECS+"task/"+release.FAMILY+"/*")
        self.assertEqual(cleanup["Condition"], launch["Condition"])
        for name in ("DispatchError", "DispatchThrottled", "ScheduleFailure", "NotificationFailure"):
            self.assertEqual(res[name]["AlarmActions"], [ALERT])
        self.assertEqual(res["FailedWorker"]["Targets"][0]["Arn"], ALERT)
        self.assertNotIn("InputPath", res["FailedWorker"]["Targets"][0])
        self.assertIn("Input", res["FailedWorker"]["Targets"][0])

    def test_reject_wrong_target_unbounded_or_unpinned_settings(self):
        for bad in [dict(project="cijwovvfnudkphjhlvxs"), dict(project="a"*20), dict(account="1"*12),
                    dict(image=IMAGE.split("@")[0]+":latest"), dict(image=IMAGE.replace("pilot","staging")),
                    dict(image=IMAGE.replace("us-east-1","us-west-2")), dict(armed="yes"),
                    dict(subnets=TARGET["subnets"][:1]*2), dict(vpc="vpc-x"), dict(alert_topic=None),
                    dict(alert_topic=ALERT.replace(ACCOUNT,"0"*12)), dict(max_minutes=True),
                    dict(max_minutes=14), dict(max_minutes=91), dict(max_active=0), dict(max_active=5),
                    dict(max_active=True), dict(secrets=dict(SECRETS, extra="x")),
                    dict(secrets=dict(SECRETS, password=SECRETS["anon"])),
                    dict(secrets=dict(SECRETS, dispatch=SECRETS["dispatch"].replace("pilot","staging")))]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release.render(**dict(ARMED, **bad))


def worker(index, minutes=1):
    return dict(taskArn=ECS+"task/"+release.FAMILY+f"/{index:032x}", clusterArn=CLUSTER,
                taskDefinitionArn=TASK, launchType="FARGATE", startedBy=release.FAMILY,
                createdAt=NOW-timedelta(minutes=minutes))


class PilotTick(TestCase):
    def setUp(self):
        function = properties(dict(ARMED, max_active=2))["Tick"]
        self.tick = ModuleType("index")
        exec(compile(function["Code"]["ZipFile"], "index.py", "exec"), self.tick.__dict__)
        env = dict(function["Environment"]["Variables"], CLUSTER=CLUSTER, GROUP="sg-"+"a"*17,
                   PROFILE_TASK=TASK, AWS_REGION="us-east-1")
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.output = self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(self.tick, "time", return_value=NOW.timestamp()))
        self.ecs = Mock()
        self.enterContext(patch.object(self.tick, "client", return_value=self.ecs))
        self.rpc = self.tick.demand
        self.demand = self.enterContext(patch.object(self.tick, "demand", return_value=True))
        self.ecs.run_task.return_value = dict(tasks=[worker(3)])
        self.inventory()

    def inventory(self, *workers):
        self.ecs.list_tasks.return_value = dict(taskArns=[w["taskArn"] for w in workers])
        self.ecs.describe_tasks.return_value = dict(tasks=list(workers))

    def deny(self):
        with self.assertRaisesRegex(RuntimeError, "^profile-dispatch-failed$"):
            self.tick.handler({}, None)
        self.ecs.run_task.assert_not_called()
        self.demand.assert_not_called()

    def test_closed_config_refuses_invocation_even_with_live_event(self):
        for bad in [dict(PROFILE_TARGET="disabled"), dict(PROJECT="x"*20), dict(MAX_ACTIVE="999"),
                    dict(AWS_REGION="us-west-2"), dict(PROFILE_TASK=TASK.split(":8")[0]),
                    dict(PROFILE_TASK=TASK.replace("pilot","staging")), dict(MAX_MINUTES="0"),
                    dict(CLUSTER=CLUSTER+"-other"), dict(DISPATCH_SECRET=SECRETS["password"])]:
            with self.subTest(bad=bad), patch.dict(os.environ, bad):
                self.deny()
        self.ecs.list_tasks.assert_not_called()

    def test_one_task_per_signal_and_active_limit(self):
        self.inventory(worker(1), worker(2))
        self.assertEqual(self.tick.handler({"count":4}, None), "active")
        self.demand.assert_called_once_with(release.PILOT_PROJECT, SECRETS["dispatch"], heartbeat=True)
        self.ecs.run_task.assert_not_called()
        self.demand.reset_mock()
        self.inventory(worker(1))
        self.assertEqual(self.tick.handler({"count":4, "task":"other"}, None), "started")
        self.ecs.list_tasks.assert_called_with(cluster=CLUSTER, startedBy=release.FAMILY)
        self.demand.assert_called_once_with(release.PILOT_PROJECT, SECRETS["dispatch"])
        args = self.ecs.run_task.call_args.kwargs
        self.assertEqual(args["count"], 1)
        self.assertEqual(args["taskDefinition"], TASK)
        self.assertEqual(args["startedBy"], release.FAMILY)
        self.assertNotIn("overrides", args)

    def test_busy_slot_calls_only_the_non_debiting_rpc(self):
        self.inventory(worker(1), worker(2))
        self.demand.side_effect = self.rpc
        config = dict(url="https://" + release.PILOT_PROJECT + ".supabase.co",
                      key="sb_publishable_fixture", token="f"*64)
        self.ecs.get_secret_value.return_value = {"SecretString":json.dumps(config)}
        with patch.object(self.tick, "HTTPSConnection") as https:
            conn = https.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = b"true"
            self.assertEqual(self.tick.handler({}, None), "active")
            self.assertEqual(conn.request.call_args.args, ("POST", "/rest/v1/rpc/written_profile_heartbeat"))
            self.assertEqual(json.loads(conn.request.call_args.kwargs["body"]), {"p_token":"f"*64})
            self.ecs.run_task.assert_not_called()

    def test_stale_task_stops_alarms_and_waits_for_fresh_signal(self):
        self.inventory(worker(1, 49), worker(2, 50))
        self.deny()
        self.ecs.stop_task.assert_called_once_with(cluster=CLUSTER, task=worker(2)["taskArn"],
                                                  reason="Written profile lifetime exceeded")
        self.inventory(worker(1, 49))
        self.demand.return_value = False
        self.assertEqual(self.tick.handler({}, None), "idle")
        self.ecs.run_task.assert_not_called()
        self.demand.return_value = True
        self.assertEqual(self.tick.handler({}, None), "started")

    def test_unknown_worker_or_incomplete_listing_cannot_stop_or_launch(self):
        for kwargs in (dict(startedBy="other"), dict(taskDefinitionArn=TASK+"1"), dict(clusterArn=CLUSTER+"2"),
                       dict(taskArn="other"), dict(createdAt=None), dict(launchType="EC2")):
            with self.subTest(bad=kwargs):
                self.inventory(dict(worker(1, 60), **kwargs))
                self.deny()
        self.inventory(worker(1, 60))
        self.ecs.describe_tasks.return_value = {"tasks":[], "failures":[{"reason":"private"}]}
        self.deny()
        self.ecs.list_tasks.return_value = dict(taskArns=[], nextToken="private")
        self.deny()
        self.ecs.stop_task.assert_not_called()
        self.assertEqual(self.output.getvalue(), "")


EVENT = "ad245071-887a-455d-a55c-c24c289ca70b"


class PoolTemplate(TestCase):
    def test_event_stays_closed_and_requires_bounded_settings(self):
        res = properties(dict(TARGET, pool_id=EVENT, max_active=16))
        self.assertEqual(res['Heartbeat']['State'], 'DISABLED')
        self.assertNotIn('Permit', res)
        self.assertNotIn('Policies', res['Worker'])
        self.assertNotIn('ecs:RunTask', json.dumps(res))
        self.assertEqual(res['Tick']['Environment']['Variables']['PROFILE_POOL_ID'], EVENT)
        env = {i['Name']: i['Value'] for i in res['Task']['ContainerDefinitions'][0]['Environment']}
        self.assertEqual(env['WRITTEN_PROFILE_POOL_ID'], EVENT)
        self.assertEqual(env['WRITTEN_PROFILE_POOL'], 'event-v1')
        self.assertEqual(env['WRITTEN_PROFILE_POOL_MINUTES'], '45')
        for bad in (dict(pool_id=''), dict(pool_id='00000000-0000-0000-0000-000000000000'),
                    dict(pool_id=False), dict(max_active=17), dict(max_minutes=30), dict(max_minutes=44)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                properties(dict(dict(TARGET, pool_id=EVENT), **bad))


class PoolTick(TestCase):
    setUp = PilotTick.setUp
    inventory = PilotTick.inventory

    def test_bounded_replenishment_and_heartbeat(self):
        with patch.dict(os.environ, PROFILE_POOL_ID=EVENT, MAX_ACTIVE="16"):
            self.demand.return_value = 8
            self.ecs.run_task.return_value = dict(tasks=[worker(i) for i in range(8)])
            self.assertEqual(self.tick.handler({"count":99, "event":"ignored"}, None), "started")
            self.demand.assert_called_once_with(release.PILOT_PROJECT, SECRETS["dispatch"], pool_id=EVENT, active=0, capacity=16)
            args = self.ecs.run_task.call_args.kwargs
            self.assertEqual(args["count"], 8)
            self.assertNotIn("overrides", args)
            self.assertFalse(args["enableExecuteCommand"])
            self.inventory(*(worker(i) for i in range(16)))
            self.demand.return_value = 0
            self.assertEqual(self.tick.handler({}, None), "active")
            self.assertEqual(self.demand.call_args.kwargs["active"],16)
            self.assertEqual(self.ecs.run_task.call_count,1)

    def test_pool_rejects_bad_demand_and_partial_launch(self):
        with patch.dict(os.environ, PROFILE_POOL_ID=EVENT):
            self.inventory(worker(1))
            for number in (True, False, -1, 2, 9, "1"):
                with self.subTest(number=number), self.assertRaises(RuntimeError):
                    self.demand.return_value = number
                    self.tick.handler({}, None)
            self.ecs.run_task.assert_not_called()
            self.inventory()
            self.demand.return_value = 2
            for tasks in ([worker(1)], [worker(1), worker(1)]):
                self.ecs.run_task.return_value = dict(tasks=tasks)
                with self.assertRaises(RuntimeError):
                    self.tick.handler({}, None)

    def test_pool_http_contract(self):
        self.demand.side_effect = self.rpc
        config = dict(url="https://" + release.PILOT_PROJECT + ".supabase.co",
                      key="sb_publishable_fixture", token="f"*64)
        self.ecs.get_secret_value.return_value = {"SecretString":json.dumps(config)}
        with patch.dict(os.environ, PROFILE_POOL_ID=EVENT), patch.object(self.tick,"HTTPSConnection") as https:
            conn = https.return_value
            reply = conn.getresponse.return_value
            reply.status = 200
            for value in (b"true", b"9", b"1.0", b"-1"):
                reply.read.return_value = value
                with self.assertRaises(RuntimeError):
                    self.tick.handler({},None)
            self.ecs.run_task.assert_not_called()
            reply.read.return_value = b"1"
            self.assertEqual(self.tick.handler({},None), "started")
            self.assertEqual(conn.request.call_args.args, ("POST","/rest/v1/rpc/written_profile_pool_dispatch"))
            with patch.dict(os.environ, PROFILE_TARGET="armed-student-sol"):
                self.assertEqual(self.tick.demand(release.PILOT_PROJECT, SECRETS["dispatch"],
                                                  pool_id=EVENT, active=0, capacity=2), 1)
                self.assertEqual(conn.request.call_args.args, ("POST","/rest/v1/rpc/student_written_profile_pool_dispatch"))
            self.assertEqual(json.loads(conn.request.call_args.kwargs["body"]),
                             {"p_token":"f"*64, "p_event":EVENT, "p_active":0, "p_capacity":2})
