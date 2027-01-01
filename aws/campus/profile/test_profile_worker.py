"""Authorization, liveness, local entrypoint and provider preflight. Offline only."""
from contextlib import redirect_stdout
from io import StringIO
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import personality_worker
import profile_store
import profile_worker as worker


class JobRuntime(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("unexpected network")))
        self.store, self.storage, self.preflight = Mock(), Mock(), Mock()
        self.ticket, self.owner = uuid4(), uuid4()
        self.store.guard.return_value = True
        self.store.take.return_value = dict(ticket=str(self.ticket), data=dict(owner=str(self.owner), versions={}, pipeline=worker.PIPELINE))
        self.store.complete.return_value = True
        self.prepare = self.enterContext(patch.object(worker.profile_job, "generate",
                                                      return_value={"claims":[1], "questions":[]}))
        self.provider = Mock()
        self.provider.return_value.metrics.return_value = {}

    def run_task(self, **options):
        return worker.run_once(self.store, self.storage, check=self.preflight,
                               provider_factory=self.provider, **options)

    def test_mismatched_pipeline_never_spends(self):
        data = self.store.take.return_value["data"]
        for mode in (None, "other", "campus-us-sol61" if worker.PIPELINE == "campus-v1" else "campus-v1"):
            data["pipeline"] = mode
            with self.assertRaises(worker.Withdrawn):
                self.run_task()
            self.store.guard.assert_called_with(self.ticket, "hold")
            self.preflight.assert_not_called()
            self.storage.assert_not_called()
            self.provider.assert_not_called()

    def test_zero_or_unknown_limits_fail_closed(self):
        for lane in ["luna", "sol"]:
            for code in worker.QUOTAS[lane]:
                for missing in [0, -1, None, "1", True, float("nan")]:
                    def read(ServiceCode, QuotaCode):
                        self.assertEqual(ServiceCode, "bedrock")
                        value = missing if QuotaCode == code else 1000000
                        return {"Quota":{"QuotaCode":QuotaCode,"Value":value}}
                    client = Mock()
                    client.get_service_quota.side_effect = read
                    with self.assertRaises(worker.BedrockError):
                        worker.quota_check(client, photos=True)
                    if lane == "luna":
                        worker.quota_check(client, photos=False)
        self.preflight.side_effect = worker.BedrockError("quota")
        with self.assertRaises(worker.BedrockError):
            self.run_task()
        self.storage.assert_not_called()
        self.provider.assert_not_called()
        self.store.guard.assert_called_with(self.ticket, "hold")
        self.store.complete.assert_not_called()

    def test_source_failure_requires_confirmed_quarantine_before_next_job(self):
        mode = "campus-us-nova-pro"
        self.store.take.return_value["data"].update(kind="source", pipeline=mode)
        for reason, hold, recover in [("timeout", True, True), ("anchors-format", True, True),
                                     ("timeout", False, False), ("quota", True, False)]:
            with self.subTest(reason=reason, hold=hold), patch.object(worker, "PIPELINE", mode), \
                    patch.object(worker.anchor_review, "generate_source",
                                 side_effect=worker.BedrockError(reason, ambiguous=True)) as run:
                self.store.guard.side_effect = lambda _, action, *args: hold if action == "hold" else True
                if recover:
                    outcome = self.run_task()
                    self.assertIs(outcome["hold_confirmed"], True)
                    self.assertEqual(outcome["status"], "held")
                else:
                    with self.assertRaises(worker.BedrockError):
                        self.run_task()
                run.assert_called_once()
                self.store.guard.assert_called_with(self.ticket, "hold")
                self.store.complete.assert_not_called()

    def test_stop_or_empty_does_no_work(self):
        stop = Event()
        stop.set()
        self.assertEqual(self.run_task(stop=stop), {"status":"stopped"})
        self.store.take.assert_not_called()
        self.store.take.return_value = None
        self.assertEqual(self.run_task(), {"status":"idle"})
        self.preflight.assert_not_called()

    def test_lease_renewal_and_lost_lease(self):
        for succeed in (True, False):
            with self.subTest(succeed=succeed):
                self.store.reset_mock()
                tick = Event()
                def advance(ticket, action, phase=None):
                    if action == "refresh":
                        tick.set()
                        return succeed
                    return True
                self.store.guard.side_effect = advance
                def prepare(*args, **kwargs):
                    self.assertTrue(tick.wait(3))
                    return dict(claims=[], questions=[])
                self.prepare.side_effect = prepare
                if succeed:
                    self.assertEqual(self.run_task(heartbeat=0.01)["status"], "complete")
                    self.store.complete.assert_called_once()
                else:
                    with self.assertRaises(worker.Withdrawn):
                        self.run_task(heartbeat=0.01)
                    self.store.complete.assert_not_called()
                    self.store.guard.assert_called_with(self.ticket, "hold")

    def test_stop_mid_job_cannot_publish(self):
        stop = Event()
        def stop_job(*args, **kwargs):
            stop.set()
            return dict(claims=[],questions=[])
        self.prepare.side_effect = stop_job
        with self.assertRaises(worker.Withdrawn):
            self.run_task(stop=stop)
        self.store.complete.assert_not_called()
        self.storage.return_value.release.assert_called_once()

    def test_lost_commit_never_submits_twice(self):
        self.store.complete.side_effect = worker.psycopg.OperationalError("unconfirmed")
        with self.assertRaises(worker.psycopg.OperationalError):
            self.run_task()
        self.store.complete.assert_called_once()
        self.prepare.assert_called_once()
        self.storage.assert_called_once_with(self.owner, self.ticket)
        self.store.guard.assert_called_with(self.ticket, "hold")
        self.storage.return_value.release.assert_called_once()

    def test_no_credentials_or_data_from_exception(self):
        def failure():
            print("sensitive-record")
            raise worker.psycopg.OperationalError("private connection string")
        with patch.object(worker, "run_task", side_effect=failure), patch.object(os, "umask"), \
                redirect_stdout(StringIO()) as logs:
            self.assertEqual(worker.main(), 1)
        self.assertEqual(json.loads(logs.getvalue()), dict(status="unconfirmed", stage="database", code=None))

    def test_untrusted_database_or_excess_privilege(self):
        ref = "x"*20
        with patch.object(profile_store.psycopg, "connect") as open_db:
            for host in ("localhost", "aws-0-us-east-1.pooler.supabase.com.example.org"):
                with self.assertRaises(ValueError), profile_store.connect(ref, host, "test"):
                    self.fail()
            open_db.assert_not_called()
            db = open_db.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = (False,)
            with self.assertRaises(PermissionError), profile_store.connect(
                    ref, "aws-0-us-east-1.pooler.supabase.com", "test"):
                self.fail()
            config = open_db.call_args.kwargs
            self.assertEqual(config["sslmode"], "verify-full")
            self.assertTrue(config["autocommit"] and Path(config["sslrootcert"]).is_file())
            self.assertEqual(config["user"], "written_profile_job."+ref)

    def test_catalogue_uses_the_same_public_graph_projections(self):
        code = inspect.getsource(personality_worker.published_names)
        statements = re.findall(r'(?:rows|identities) = db.execute\("""(.*?)"""\).fetchall', code, re.S)
        self.assertEqual(len(statements), 2)
        sql = Path(__file__).with_name("catalogue.sql").read_text()
        for query in statements:
            self.assertIn(" ".join(query.split()), " ".join(sql.split()))

class Template(TestCase):
    def test_process_pins_the_quota_model_and_mode_together(self):
        config = dict(WRITTEN_PROFILE_MODE="campus-us-sol61", AWS_REGION="us-east-1",
                      AWS_EXECUTION_ENV="AWS_ECS_FARGATE")
        for absent in (None, *config.keys()):
            env = {k: v for k, v in config.items() if k != absent}
            env.update(PYTHONPATH=os.pathsep.join(sys.path), PATH=os.environ["PATH"])
            raw = subprocess.check_output([sys.executable, "-B", "-c",
                "import json, profile_worker as w; print(json.dumps([w.MODEL,w.PIPELINE,w.QUOTAS]))"],
                env=env, timeout=20)
            mode = ["gpt-6.1-sol", "campus-us-sol61", {"sol":["L-8C5F762B"],"luna":["L-AB39D760"]}]
            original = ["gpt-6.2-sol", "campus-v1", {"sol":["L-90349BF7","L-E07C0CD5"],
                                                    "luna":["L-2BB94F7C","L-C587712D"]}]
            self.assertEqual(json.loads(raw), original if absent else mode)

    def test_one_shot_permissions(self):
        from worker_task import template
        base = "arn:aws:secretsmanager:us-east-1:111122223333:secret:written/staging/profile/"
        args = dict(account="111122223333", digest="sha256:"+"1"*64, project="x"*20,
                    pooler="aws-0-us-east-1.pooler.supabase.com", vpc="vpc-"+"a"*17,
                    password_arn=base+"password-abcdef", anon_arn=base+"anon-abcdef")
        resources = template(**args)["Resources"]
        self.assertEqual(set(resources), {"Group","Worker","Pull","Logs","Task"})
        statement, quota = resources["Worker"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual(statement["Action"], "bedrock-mantle:CreateInference")
        self.assertEqual(statement["Condition"]["StringEquals"]["bedrock-mantle:Model"],
                         [worker.smoke.LUNA,worker.smoke.SOL])
        self.assertEqual(quota["Action"], "servicequotas:GetServiceQuota")
        self.assertNotIn("GetSecretValue", str(resources["Worker"]))
        self.assertNotIn("CreateInference", str(resources["Pull"]))
        task = resources["Task"]["Properties"]
        self.assertNotEqual(task["ExecutionRoleArn"], task["TaskRoleArn"])
        container, = task["ContainerDefinitions"]
        self.assertTrue(container["Image"].endswith("@"+args["digest"]))
        self.assertNotIn(base, str(container["Environment"]))
        self.assertNotIn("SecurityGroupIngress", resources["Group"]["Properties"])
        self.assertEqual([e["ToPort"] for e in resources["Group"]["Properties"]["SecurityGroupEgress"]],
                         [443,6543])
        us = template(**args, pipeline="campus-us-sol61")["Resources"]
        self.assertIn(dict(Name="WRITTEN_PROFILE_MODE", Value="campus-us-sol61"),
                      us["Task"]["Properties"]["ContainerDefinitions"][0]["Environment"])
        policy = us["Worker"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertNotRegex(str(policy), "6[.]2|global[.]|bedrock-mantle|GetSecretValue")
        sol, sol_models, luna, luna_models, project, quotas = policy
        for item, models, name, action in [(sol, sol_models, "gpt-6.1-sol", "InvokeModelWithResponseStream"),
                                           (luna, luna_models, "gpt-6-luna", "InvokeModel")]:
            expected = ["bedrock:InvokeModel", "bedrock:" + action] if item is sol else "bedrock:" + action
            self.assertEqual(item["Action"], expected)
            self.assertEqual(models["Action"], item["Action"])
            self.assertEqual(item["Resource"], "arn:aws:bedrock:us-east-1:111122223333:inference-profile/us.openai." + name)
            self.assertEqual(models["Condition"]["ArnEquals"]["bedrock:InferenceProfileArn"], item["Resource"])
            self.assertEqual(set(models["Resource"]), {f"arn:aws:bedrock:{reg}::foundation-model/openai.{name}"
                                                       for reg in ("us-east-1", "us-east-2", "us-west-2")})
        self.assertEqual(project["Resource"], "arn:aws:bedrock:us-east-1:111122223333:project/default")
        self.assertEqual(project["Condition"]["ArnEquals"]["bedrock:ModelArn"], [sol["Resource"], luna["Resource"]])
        self.assertEqual(quotas, quota)
        with self.assertRaises(ValueError):
            template(**args, pipeline="global")
        for k, v in (("password_arn",base+"other-abcdef"),("account","111122223334"),
                     ("pooler","example.com"),("digest","latest"),("anon_arn","RAW_KEY")):
            with self.assertRaises(ValueError):
                template(**dict(args, **{k:v}))


class EventRuntime(TestCase):
    def setUp(self):
        self.event = uuid4()
        self.env = dict(WRITTEN_PROFILE_POOL="event-v1", WRITTEN_PROFILE_POOL_ID=str(self.event),
                        WRITTEN_PROFILE_POOL_MINUTES="45")
        self.project = worker.profile_replay.PROJECT

    def test_explicit_binding_or_one_shot(self):
        self.assertIsNone(worker.event_settings({}, self.project))
        with patch.object(worker, "PIPELINE", "campus-us-sol61"):
            self.assertEqual(worker.event_settings(self.env, self.project), (self.event, 45))
            from profile_dispatch import PILOT_PROJECT
            self.assertEqual(worker.event_settings(self.env, PILOT_PROJECT), (self.event, 45))
            with self.assertRaises(ValueError):
                worker.event_settings(self.env, "x"*20)
            for key in self.env:
                with self.assertRaises(ValueError):
                    worker.event_settings({k:v for k,v in self.env.items() if k != key}, self.project)
            for change in (dict(WRITTEN_PROFILE_POOL=""), dict(WRITTEN_PROFILE_POOL_ID="0"*32),
                           dict(WRITTEN_PROFILE_POOL_MINUTES="44"), dict(WRITTEN_PROFILE_POOL_MINUTES="91"),
                           dict(WRITTEN_PROFILE_POOL_MINUTES="+30")):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    worker.event_settings({**self.env, **change}, self.project)
        with patch.object(worker, "PIPELINE", "campus-v1"), self.assertRaises(ValueError):
            worker.event_settings(self.env, self.project)

    def test_student_scope_on_existing_auth_project_requires_independent_worker_path(self):
        from profile_dispatch import PILOT_PROJECT
        bindings = dict(self.env, WRITTEN_PROFILE_STUDENT_PROJECT=PILOT_PROJECT,
                        WRITTEN_PROFILE_STUDENT_SCHEMA="student_private")
        with patch.object(worker, "PIPELINE", "campus-us-sol-breadth"):
            self.assertEqual(worker.event_settings(bindings, PILOT_PROJECT), (self.event, 45))
            for change in [dict(WRITTEN_PROFILE_STUDENT_PROJECT="x"*20),
                           dict(WRITTEN_PROFILE_STUDENT_SCHEMA="private")]:
                with self.assertRaises(ValueError):
                    worker.event_settings(dict(bindings, **change), PILOT_PROJECT)

    def test_idle_window_polling_and_stop(self):
        store, stop = Mock(), Mock()
        stop.is_set.return_value = False
        lease = {"ticket": str(uuid4()), "data": {"pipeline":"campus-us-sol61"}}
        store.pool_take.side_effect = [{}, lease, {}, None]
        with patch.object(worker, "monotonic", return_value=5):
            self.assertIsNone(worker.await_job(store, self.event, 5, stop))
            store.pool_take.assert_not_called()
            self.assertIs(worker.await_job(store, self.event, 10, stop), lease)
            self.assertIsNone(worker.await_job(store, self.event, 10, stop))
            self.assertEqual(stop.wait.call_count, 2)
            stop.is_set.return_value = True
            self.assertIsNone(worker.await_job(store, self.event, 10, stop))
            self.assertEqual(store.pool_take.call_count, 4)
            store.take.assert_not_called()

    def test_confirmed_source_hold_keeps_warm_slot_without_counting_success(self):
        with patch.object(worker, "isolated_turn", side_effect=[11, 10, 0]) as turn:
            result = worker.run_pool(Mock(), worker.monotonic()+60, Event())
            self.assertEqual(result, dict(status="idle", completed=1))
            self.assertEqual(turn.call_count, 3)

    def test_never_relaunch_after_failure_drain_or_stop(self):
        stop = Event()
        with patch.object(worker, "isolated_turn", side_effect=[10, -9, 10]) as turn:
            result = worker.run_pool(Mock(), worker.monotonic()+60, stop)
            self.assertEqual(result, dict(status="held", stage="pool", completed=1))
            self.assertEqual(turn.call_count, 2)
            self.assertEqual(worker.run_pool(Mock(), 0, stop)["completed"], 0)
            stop.set()
            self.assertEqual(worker.run_pool(Mock(), worker.monotonic()+60, stop)["completed"], 0)
            self.assertEqual(turn.call_count, 2)

    def test_fresh_process_per_profile_and_redacted_errors(self):
        # Independent interpreter, no database, SDK, identifiers or network.
        # A pipe supplies deterministic fixture turns to successive children.
        code = """
import os, json, profile_worker as w
r, q = os.pipe()
os.write(q, b'ccx')
os.close(q)
local_state = []
def process():
    print("private helper detail")
    assert not local_state
    local_state.append("private owner")
    if os.read(r, 1) == b'c':
        return dict(status="complete")
    raise RuntimeError("private owner")
print(json.dumps(w.run_pool(process, w.monotonic()+10, w.Event())))
os.close(r)
"""
        raw = subprocess.check_output([sys.executable, "-B", "-c", code], timeout=20,
            env={"PYTHONPATH":os.pathsep.join(sys.path), "PATH":os.environ["PATH"]}, text=True)
        self.assertEqual([json.loads(row) for row in raw.splitlines()],
                         [dict(status="complete"),dict(status="complete"),
                          dict(status="held",stage="worker"),dict(status="held",stage="pool",completed=2)])
