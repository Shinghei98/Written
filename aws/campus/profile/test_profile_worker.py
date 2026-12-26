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
