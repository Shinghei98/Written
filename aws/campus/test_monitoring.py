"""Offline checks for the independent pilot alarm stack."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest

import monitoring


ACCOUNT = "111122223333"
TOPIC = f"arn:aws:sns:us-east-1:{ACCOUNT}:written-pilot-profile-alerts"
INBOX = "written-campus-pilot-alerts-Inbox-AbCdEf012345"
CONFIG = dict(account=ACCOUNT, topic=TOPIC, inbox=INBOX)
for lane in ("profile", "stickers"):
    stack = "written-campus-pilot-" + lane
    CONFIG[lane] = dict(Cluster=stack if lane == "profile" else stack+"-Cluster-AbCdEf012345",
                        Tick=stack+"-Tick-AbCdEf012345", Heartbeat=stack+"-Heartbeat-AbCdEf012345")


class Monitoring(unittest.TestCase):
    def setUp(self):
        template = monitoring.render(CONFIG)
        self.assertLess(len(json.dumps(template).encode()), 51200)
        self.alarms, self.rules = {}, {}
        for key, resource in template["Resources"].items():
            group = {"AWS::CloudWatch::Alarm": self.alarms, "AWS::Events::Rule": self.rules}[resource["Type"]]
            group[key] = resource["Properties"]
        self.assertEqual((len(self.alarms), len(self.rules)), (10, 2))

    def test_alarm_destinations_metrics_and_dimensions(self):
        observed = set()
        for item in self.alarms.values():
            self.assertEqual(item["Period"], 60)
            self.assertEqual(item["TreatMissingData"], "notBreaching")
            self.assertNotIn("OKActions", item)
            self.assertNotIn("InsufficientDataActions", item)
            if item["Namespace"] == "AWS/SQS":
                self.assertFalse(item["ActionsEnabled"])
                self.assertNotIn("AlarmActions", item)
                self.assertEqual(item["Dimensions"], [{"Name":"QueueName","Value":INBOX}])
                self.assertEqual(item["Statistic"], "Maximum")
                continue
            self.assertTrue(item["ActionsEnabled"])
            self.assertEqual(item["AlarmActions"], [TOPIC])
            self.assertEqual((item["Statistic"], item["Threshold"], item["EvaluationPeriods"]), ("Sum",1,1))
            dim, = item["Dimensions"]
            observed.add((item["Namespace"], item["MetricName"], dim["Name"], json.dumps(dim["Value"])))
        expected = set()
        for lane in ("profile", "stickers"):
            for metric in ("Errors", "Throttles"):
                expected.add(("AWS/Lambda", metric, "FunctionName", json.dumps(CONFIG[lane]["Tick"])))
            for rule in (CONFIG[lane]["Heartbeat"], {"Ref":lane.title()+"TaskFailure"}):
                expected.add(("AWS/Events", "FailedInvocations", "RuleName", json.dumps(rule)))
        self.assertEqual(observed, expected)
        self.assertEqual(self.alarms["InboxAge"]["MetricName"], "ApproximateAgeOfOldestMessage")
        self.assertEqual(self.alarms["InboxAge"]["Threshold"], 300)
        self.assertEqual(self.alarms["InboxBacklog"]["MetricName"], "ApproximateNumberOfMessagesVisible")
        self.assertEqual(self.alarms["InboxBacklog"]["DatapointsToAlarm"], 2)

    def test_event_pattern_only_and_static_payload(self):
        for lane in ("profile", "stickers"):
            rule = self.rules[lane.title()+"TaskFailure"]
            self.assertEqual(set(rule), {"Name","EventPattern","State","Targets"})
            self.assertEqual(rule["State"], "ENABLED")
            self.assertEqual(rule["EventPattern"], {
                "account":[ACCOUNT], "region":["us-east-1"], "source":["aws.ecs"],
                "detail-type":["ECS Task State Change"],
                "detail":{"clusterArn":[f"arn:aws:ecs:us-east-1:{ACCOUNT}:cluster/"+CONFIG[lane]["Cluster"]],
                          "lastStatus":["STOPPED"],
                          "$or":[{"stopCode":[{"anything-but":"EssentialContainerExited"}]},
                                 {"containers":{"exitCode":[{"anything-but":0}]}}]}})
            target, = rule["Targets"]
            self.assertEqual(set(target), {"Id","Arn","Input","RetryPolicy"})
            self.assertEqual(target["Arn"], TOPIC)
            self.assertEqual(json.loads(target["Input"]), f"Written pilot {lane} task failed or stopped.")
            self.assertLessEqual(target["RetryPolicy"]["MaximumRetryAttempts"], 2)

    def test_existing_topic_policy_name_scope(self):
        path = Path(__file__).with_name("profile")/"pilot_alerts.json"
        policy = json.loads(path.read_text())["Resources"]["TopicPolicy"]["Properties"]["PolicyDocument"]
        prefixes = {s["Sid"]:s["Condition"]["ArnLike"]["aws:SourceArn"]["Fn::Sub"]
                    for s in policy["Statement"]}
        names = set()
        for key, blocks, field in (("ProfileAlarms",self.alarms,"AlarmName"),
                                   ("ProfileTaskFailures",self.rules,"Name")):
            self.assertTrue(prefixes[key].endswith("written-campus-pilot-profile-*"))
            for item in blocks.values():
                name = item[field]
                self.assertTrue(name.startswith("written-campus-pilot-profile-"))
                self.assertNotIn(name, names)
                self.assertLessEqual(len(name), 64)
                names.add(name)

    def test_wrong_stack_or_extra_targets_rejected(self):
        for key, value in (("account",123),("topic",TOPIC.replace(ACCOUNT,"0"*12)),
                           ("topic",TOPIC.replace("east","west")),("inbox",INBOX+"-x"),
                           ("profile",CONFIG["stickers"]),("secrets",{}),("actions",[])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                monitoring.render(dict(CONFIG, **{key:value}))
        for lane in ("profile","stickers"):
            for key in ("Cluster","Tick","Heartbeat","Target"):
                bad = deepcopy(CONFIG)
                bad[lane][key] = bad[lane].get(key, "arbitrary").replace("pilot","staging")
                with self.subTest(lane=lane,key=key), self.assertRaises(ValueError):
                    monitoring.render(bad)

    def test_cli_accepts_only_one_metadata_record_and_does_not_echo_invalid_data(self):
        cmd = [sys.executable, "-B", monitoring.__file__]
        valid = json.dumps(CONFIG)
        ok = subprocess.run(cmd, input=valid, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(ok.stdout), monitoring.render(CONFIG))
        for bad in ('{"topic":"private",'+valid[1:], valid+"private", "private"*1500):
            failure = subprocess.run(cmd, input=bad, capture_output=True, text=True)
            self.assertNotEqual(failure.returncode, 0)
            self.assertFalse(failure.stdout)
            self.assertNotIn("private", failure.stderr)


if __name__ == "__main__":
    unittest.main()
