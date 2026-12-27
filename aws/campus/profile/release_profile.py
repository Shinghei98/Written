"""Render the ordinary pilot stack locally. This never contacts AWS or enables a schedule."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import dispatch_task
    import profile_dispatch
    import shared_pool as pool
    from stacks import REGION, allow, att, ref, resource, role
    from worker_task import us_role
finally:
    sys.path.pop(0)


PILOT_PROJECT = profile_dispatch.PILOT_PROJECT
FAMILY = profile_dispatch.PILOT_FAMILY
REPOSITORY = "written-campus-pilot/profile"
POOLER = "aws-0-us-east-1.pooler.supabase.com"
PIPELINE = "campus-us-sol61"


def validate(account, project, vpc, subnets, image, secrets, alert_topic, armed):
    if (type(armed) is not bool or project != PILOT_PROJECT or not re.fullmatch("[0-9]{12}", account)
            or not re.fullmatch("vpc-[a-f0-9]{17}", vpc)
            or not isinstance(subnets, list) or len(subnets) != 2 or len(set(subnets)) != 2
            or not all(re.fullmatch("subnet-[a-f0-9]{17}", item) for item in subnets)):
        raise ValueError("invalid-pilot-target")
    registry = f"{account}.dkr.ecr.{REGION}.amazonaws.com/{REPOSITORY}"
    if not re.fullmatch(re.escape(registry) + "@sha256:[0-9a-f]{64}", image):
        raise ValueError("invalid-pilot-image")
    prefix = f"arn:aws:secretsmanager:{REGION}:{account}:secret:written/pilot/profile/"
    if (not isinstance(secrets, dict) or secrets.keys() != {"password", "anon", "dispatch"}
            or any(not re.fullmatch(re.escape(prefix + name) + "-[A-Za-z0-9]{6}", arn)
                   for name, arn in secrets.items())):
        raise ValueError("invalid-pilot-secrets")
    if (armed or alert_topic is not None) and (
            not isinstance(alert_topic, str)
            or not re.fullmatch(f"arn:aws:sns:{REGION}:{account}:written-pilot-profile-alerts", alert_topic)):
        raise ValueError("invalid-pilot-alert-topic")


def worker_resources(account, vpc, image, secrets, minutes, armed, pool_id=None):
    worker = us_role(account)
    worker_policy, = worker["Properties"]["Policies"]
    worker_policy["PolicyName"] = "ProfileUSRuntime"
    worker_policy["PolicyDocument"]["Statement"].append(allow("servicequotas:GetServiceQuota", "*"))
    creds = {name.upper(): secrets[name] for name in ("password", "anon")}
    pull = role(account, [
        allow("ecr:GetAuthorizationToken", "*"),
        allow(["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
              f"arn:aws:ecr:{REGION}:{account}:repository/{REPOSITORY}"),
        allow(["logs:CreateLogStream", "logs:PutLogEvents"], att("WorkerLogs")),
        allow("secretsmanager:GetSecretValue", list(creds.values())),
    ])
    pull["Properties"]["Policies"][0]["PolicyName"] = "ProfilePull"
    if not armed:
        for definition in (worker, pull):
            del definition["Properties"]["Policies"]
    env = dict(MODE=PIPELINE, REF=PILOT_PROJECT, POOLER=POOLER)
    if pool_id is not None:
        env.update(POOL="event-v1", POOL_ID=pool_id, POOL_MINUTES=str(minutes))
    container = dict(
        Name="profile", Image=image, Essential=True, User="65534:65534", StopTimeout=120,
        # GNU timeout bounds a running worker even when EventBridge is off.
        EntryPoint=["/usr/bin/timeout", "--kill-after=110s", f"{minutes}m",
                    "python", "-B", "aws/campus/profile/profile_worker.py"],
        Environment=[dict(Name="WRITTEN_PROFILE_" + k, Value=v) for k, v in env.items()],
        Secrets=[dict(Name="WRITTEN_PROFILE_" + k, ValueFrom=v) for k, v in creds.items()],
        LinuxParameters={"Capabilities": {"Drop": ["ALL"]}},
        LogConfiguration=dict(LogDriver="awslogs", Options={
            "awslogs-group": ref("WorkerLogs"), "awslogs-region": REGION, "awslogs-stream-prefix": "profile"}))
    return dict(
        Cluster=resource("ECS::Cluster", ClusterName=FAMILY),
        WorkerLogs=resource("Logs::LogGroup", RetentionInDays=7),
        Worker=worker, Pull=pull,
        Group=resource("EC2::SecurityGroup", VpcId=vpc, GroupDescription="Written pilot profile egress",
            SecurityGroupEgress=[dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0")
                                 for p in (443, 6543)]),
        Task=resource("ECS::TaskDefinition", Family=FAMILY, Cpu="1024", Memory="4096",
            RequiresCompatibilities=["FARGATE"], NetworkMode="awsvpc", ExecutionRoleArn=att("Pull"),
            TaskRoleArn=att("Worker"), RuntimePlatform=dict(CpuArchitecture="X86_64",
            OperatingSystemFamily="LINUX"), ContainerDefinitions=[container]))


def monitors(topic):
    def alarm(service, metric, dimension, name):
        return resource("CloudWatch::Alarm", Namespace="AWS/" + service, MetricName=metric,
            Dimensions=[dict(Name=dimension, Value=ref(name))], Statistic="Sum", Period=60,
            EvaluationPeriods=1, Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",
            TreatMissingData="notBreaching", AlarmActions=[topic])

    # ECS can fail before starting Python. Never forward the event, job, or exit diagnostics.
    pattern = {"source": ["aws.ecs"], "detail-type": ["ECS Task State Change"],
               "detail": {"clusterArn": [att("Cluster")], "taskDefinitionArn": [ref("Task")],
                          "lastStatus": ["STOPPED"],
                          "$or": [{"stopCode": [{"anything-but": "EssentialContainerExited"}]},
                                  {"containers": {"exitCode": [{"anything-but": 0}]}}]}}
    return dict(
        FailedWorker=resource("Events::Rule", EventPattern=pattern, State="ENABLED",
            Targets=[dict(Id="Alert", Arn=topic, Input=json.dumps("Written pilot profile task failed or stopped."))]),
        DispatchError=alarm("Lambda", "Errors", "FunctionName", "Tick"),
        DispatchThrottled=alarm("Lambda", "Throttles", "FunctionName", "Tick"),
        ScheduleFailure=alarm("Events", "FailedInvocations", "RuleName", "Heartbeat"),
        NotificationFailure=alarm("Events", "FailedInvocations", "RuleName", "FailedWorker"))


def render(*, account, project, vpc, subnets, image, secrets, alert_topic=None, max_active=1,
           max_minutes=45, armed=False, shared_pool=False, pool_id=None):
    """Create one stack with no invocation grants by default. Arming never enables the clock."""
    validate(account, project, vpc, subnets, image, secrets, alert_topic, armed)
    profile_dispatch.limits(max_active, max_minutes, pool_id)
    resources = worker_resources(account, vpc, image, secrets, max_minutes, armed, pool_id)
    variables = dict(PROFILE_TARGET="armed-pilot" if armed else "disabled", PROJECT=project,
                     CLUSTER=att("Cluster"), GROUP=att("Group", "GroupId"), SUBNETS=",".join(subnets),
                     PROFILE_TASK=ref("Task"), DISPATCH_SECRET=secrets["dispatch"],
                     MAX_ACTIVE=str(max_active), MAX_MINUTES=str(max_minutes))
    if pool_id is not None:
        variables["PROFILE_POOL_ID"] = pool_id
    resources.update(dispatch_task.dispatcher_resources(account, variables, [att("Pull"), att("Worker")],
        enabled=False, reserved=armed, armed=armed,
        task_arns=f"arn:aws:ecs:{REGION}:{account}:task/{FAMILY}/*"))
    pool.configure(resources, armed=armed, shared_pool=shared_pool)
    if armed:
        resources.update(monitors(alert_topic))
    outputs = dict(Cluster=att("Cluster"), Task=ref("Task"), Group=att("Group", "GroupId"),
                   Pull=att("Pull"), Worker=att("Worker"), WorkerLogs=ref("WorkerLogs"),
                   Tick=ref("Tick"), Rule=ref("Heartbeat"), DispatchLogs=ref("Logs"))
    return dict(AWSTemplateFormatVersion="2010-09-09", Resources=resources,
                Description="Written pilot, bounded profile dispatch. Schedule disabled.",
                Outputs={key: dict(Value=value) for key, value in outputs.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--arm", action="store_true", help="Render runtime grants. Leave the schedule disabled.")
    parser.add_argument("--shared-pool", action="store_true", help="Use a DynamoDB lock with --arm.")
    args = parser.parse_args()
    if args.shared_pool and not args.arm:
        parser.error("--shared-pool requires --arm")
    try:
        template = render(armed=args.arm, shared_pool=args.shared_pool, **json.load(sys.stdin))
    except (TypeError, ValueError):
        raise SystemExit("Invalid pilot metadata. Check the target, digest, permission and alarm bindings.") from None
    print(json.dumps(template, indent=2))
