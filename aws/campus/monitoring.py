"""Render passive pilot monitoring from stack metadata on stdin. No AWS SDK or network."""
import json
import re
import sys

REGION = "us-east-1"
PREFIX = "written-campus-pilot-profile-ops-"
LANES = ("profile", "stickers")
SUFFIX = "-[a-zA-Z0-9]{12}"
CONTEXT = "com.aws.cloudformation.Context"


def require(ok):
    if not ok:
        raise ValueError("invalid pilot monitoring metadata")


def validate(config):
    # Accept only known names from the two existing worker stacks and the alert stack.
    require(type(config) is dict and set(config) == {"account", "topic", "inbox", *LANES})
    account = config["account"]
    require(isinstance(account, str) and re.fullmatch("[0-9]{12}", account))
    require(config["topic"] == f"arn:aws:sns:{REGION}:{account}:written-pilot-profile-alerts")
    require(isinstance(config["inbox"], str) and
            re.fullmatch("written-campus-pilot-alerts-Inbox" + SUFFIX, config["inbox"]))
    for lane in LANES:
        items = config[lane]
        require(type(items) is dict and set(items) == {"Cluster", "Tick", "Heartbeat"})
        for key, name in items.items():
            base = "written-campus-pilot-" + lane
            if (lane, key) != ("profile", "Cluster"):
                base += "-" + key + SUFFIX
            require(isinstance(name, str) and re.fullmatch(base, name))


def alarm(name, namespace, metric, dimension, value, *, topic=None, threshold=1, periods=1):
    props = dict(AlarmName=PREFIX + name, Namespace="AWS/" + namespace, MetricName=metric,
                 Dimensions=[dict(Name=dimension, Value=value)],
                 Statistic="Maximum" if namespace == "SQS" else "Sum",
                 Period=60, EvaluationPeriods=periods, DatapointsToAlarm=periods,
                 Threshold=threshold, ComparisonOperator="GreaterThanOrEqualToThreshold",
                 TreatMissingData="notBreaching", ActionsEnabled=topic is not None)
    if topic:
        props["AlarmActions"] = [topic]
    why = "Show unread alerts without publishing into their own queue." if not topic else (
        "Report dispatcher or event delivery failures to the private inbox.")
    return dict(Type="AWS::CloudWatch::Alarm", Properties=props,
                Metadata={CONTEXT: dict(why=why, must=["No automatic recovery or worker invocation."])})


def stopped(account, cluster, lane, topic):
    # A failed launch may have no container exit code. Ignore normal one-shot completion.
    pattern = {
        "source": ["aws.ecs"], "detail-type": ["ECS Task State Change"],
        "account": [account], "region": [REGION],
        "detail": {
            "clusterArn": [f"arn:aws:ecs:{REGION}:{account}:cluster/{cluster}"],
            "lastStatus": ["STOPPED"],
            "$or": [{"stopCode": [{"anything-but": "EssentialContainerExited"}]},
                    {"containers": {"exitCode": [{"anything-but": 0}]}}],
        },
    }
    # Replacing the event entirely keeps task metadata and provider errors out of SNS.
    target = dict(Id="Alert", Arn=topic, Input=json.dumps(f"Written pilot {lane} task failed or stopped."),
                  RetryPolicy=dict(MaximumRetryAttempts=2, MaximumEventAgeInSeconds=300))
    return dict(Type="AWS::Events::Rule",
                Properties=dict(Name=PREFIX + lane + "-task-failure", EventPattern=pattern,
                                State="ENABLED", Targets=[target]),
                Metadata={CONTEXT: dict(why="Watch for ECS failures including pre-start exits.",
                                        must=["Event pattern only. Publish a constant message."])})


def render(config):
    validate(config)
    resources = {}
    for lane in LANES:
        items = config[lane]
        label = lane.title()
        rule = label + "TaskFailure"
        resources[rule] = stopped(config["account"], items["Cluster"], lane, config["topic"])
        for metric in ("Errors", "Throttles"):
            resources[label + metric] = alarm(lane + "-" + metric.lower(), "Lambda", metric,
                                               "FunctionName", items["Tick"], topic=config["topic"])
        for logical, name in (("Heartbeat", items["Heartbeat"]), ("Notification", {"Ref": rule})):
            resources[label + logical + "Failure"] = alarm(
                lane + "-" + logical.lower() + "-delivery", "Events", "FailedInvocations",
                "RuleName", name, topic=config["topic"])

    # The monitored queue subscribes to the alert topic. Its alarms are console-only.
    resources["InboxAge"] = alarm("inbox-age", "SQS", "ApproximateAgeOfOldestMessage", "QueueName",
                                  config["inbox"], threshold=300)
    resources["InboxBacklog"] = alarm("inbox-backlog", "SQS", "ApproximateNumberOfMessagesVisible",
                                      "QueueName", config["inbox"], periods=2)
    return dict(AWSTemplateFormatVersion="2010-09-09",
                Description="Passive Written pilot alarms and sanitized ECS failure events in us-east-1.",
                Metadata={"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"},
                          CONTEXT: dict(must=["No worker schedules, task launches or IAM changes."])},
                Resources=resources)


def unique_keys(items):
    values = dict(items)
    require(len(items) == len(values))
    return values


if __name__ == "__main__":
    try:
        source = sys.stdin.read(8193)
        require(len(source) <= 8192)
        print(json.dumps(render(json.loads(source, object_pairs_hook=unique_keys)), separators=(",", ":")))
    except (ValueError, RecursionError):
        sys.exit("Invalid monitoring metadata. Supply the pilot account, topic, inbox and both stack names.")
