"""Fake the operator session, including tasks completing on different polls."""
import unittest
from unittest.mock import Mock, patch

import run
import stacks
from test_stage import ACCOUNT, BASE, ECS, OTHER


def output(data):
    return {"Stacks": [{"Tags": [stacks.TAG], "StackStatus": "CREATE_COMPLETE",
                        "Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in data.items()]}]}


class Runner(unittest.TestCase):
    def test_live_inference_requires_positive_applied_mantle_quotas(self):
        def ready(modelId):
            return dict(modelId=modelId, authorizationStatus="AUTHORIZED", regionAvailability="AVAILABLE",
                        entitlementAvailability="AVAILABLE", agreementAvailability={"status": "AVAILABLE"})

        values = {"L-2BB94F7C": 50000, "L-C587712D": 10000, "L-90349BF7": 50000, "L-E07C0CD5": 10000}

        def applied(ServiceCode, QuotaCode):
            self.assertEqual(ServiceCode, "bedrock")
            return {"Quota": {"QuotaCode": QuotaCode, "Value": values[QuotaCode]}}

        self.api.get_foundation_model_availability.side_effect = ready
        self.api.get_service_quota.side_effect = applied
        run.require_mantle_quotas(self.api)
        self.assertEqual(self.api.get_service_quota.call_count, 4)
        for code in values:
            for choice in (dict(live=["inference"]), dict(integration="sha256:" + "0"*64, bedrock=True)):
                for bad in (0, None):
                    with self.subTest(code=code, choice=choice, value=bad), patch.dict(values, {code: bad}):
                        with self.assertRaisesRegex(RuntimeError, code):
                            run.run(self.aws, ACCOUNT, self.batch, **choice)
                        self.api.run_task.assert_not_called()
                        self.api.describe_stacks.assert_not_called()

    def setUp(self):
        self.aws = Mock()
        self.api = self.aws.client.return_value
        self.api.get_caller_identity.return_value = dict(Account=ACCOUNT)
        self.batch = "abcdef1234567890"
        self.jobs = {k.title() + "Job": ECS + "task-definition/written-campus-staging-offline-"
                     + k.title() + "Job-xyz:1" for k in stacks.LANES}

    def test_wrong_account_and_stack_fail_before_launch(self):
        with self.assertRaises(ValueError):
            run.run(self.aws, OTHER, self.batch)
        self.api.describe_stacks.assert_not_called()
        missing = output(BASE)
        missing["Stacks"][0]["Tags"] = []
        self.api.describe_stacks.return_value = missing
        with self.assertRaises(ValueError):
            run.run(self.aws, ACCOUNT, self.batch)
        self.api.run_task.assert_not_called()

    @patch("run.time.sleep")
    def test_one_launch_per_lane_and_no_retry_on_failure(self, _):
        self.api.describe_stacks.side_effect = [output(BASE), output(self.jobs)]
        records = [dict(taskArn=lane, lastStatus="STOPPED",
                        containers=[dict(name=lane, exitCode=int(lane == "pet"))]) for lane in stacks.LANES]
        self.api.run_task.side_effect = [dict(tasks=[r]) for r in records]
        self.api.describe_tasks.side_effect = [
            dict(tasks=[dict(records[0], lastStatus="RUNNING"), *records[1:]]),
            dict(tasks=records)]
        with patch("builtins.print"):
            self.assertEqual(run.run(self.aws, ACCOUNT, self.batch), dict(pet=False, origin=True, inference=True))
        self.assertEqual(self.api.run_task.call_count, 3)
        self.assertEqual(self.api.describe_tasks.call_count, 2)
        self.assertEqual(len({c.kwargs["clientToken"] for c in self.api.run_task.call_args_list}), 3)
        self.assertTrue(all("overrides" not in c.kwargs for c in self.api.run_task.call_args_list))

    def test_unsettled_agreements_do_not_start_live_tasks(self):
        def ready(modelId):
            return dict(modelId=modelId, authorizationStatus="AUTHORIZED", regionAvailability="AVAILABLE",
                        entitlementAvailability="AVAILABLE", agreementAvailability={"status": "AVAILABLE"})

        self.api.get_foundation_model_availability.side_effect = ready
        run.require_models(self.api)
        self.assertEqual(self.api.get_foundation_model_availability.call_count, 2)
        for status in ("NOT_AVAILABLE", "PENDING", "ERROR", None):
            for choice in (dict(live=["inference"]), dict(integration="sha256:" + "0"*64, bedrock=True)):
                self.api.get_foundation_model_availability.side_effect = [
                    ready("openai.gpt-6-luna"), dict(ready("openai.gpt-6.2-sol"),
                        agreementAvailability={"status": status})]
                with self.assertRaisesRegex(RuntimeError, "openai.gpt-6.2-sol"):
                    run.run(self.aws, ACCOUNT, self.batch, **choice)
                self.api.run_task.assert_not_called()
                self.api.describe_stacks.assert_not_called()
