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
STUDENT_REPOSITORY = "written-campus-student/profile"
POOLER = "aws-0-us-east-1.pooler.supabase.com"
PIPELINE = "campus-us-sol61"
NOVA_PIPELINE = "campus-us-nova-pro"


def validate(account, project, vpc, subnets, image, secrets, alert_topic, armed, *, student_sol=False):
    if (type(armed) is not bool or project != PILOT_PROJECT
            or not re.fullmatch("[0-9]{12}", account)
            or not re.fullmatch("vpc-[a-f0-9]{17}", vpc)
            or not isinstance(subnets, list) or len(subnets) != 2 or len(set(subnets)) != 2
            or not all(re.fullmatch("subnet-[a-f0-9]{17}", item) for item in subnets)):
        raise ValueError("invalid-pilot-target")
    repo = STUDENT_REPOSITORY if student_sol else REPOSITORY
    registry = f"{account}.dkr.ecr.{REGION}.amazonaws.com/{repo}"
    if not re.fullmatch(re.escape(registry) + "@sha256:[0-9a-f]{64}", image):
        raise ValueError("invalid-pilot-image")
    deployment = "student" if student_sol else "pilot"
    prefix = f"arn:aws:secretsmanager:{REGION}:{account}:secret:written/{deployment}/profile/"
    expected = {"password", "anon", "dispatch"}
    if student_sol:
        expected.update({"openai_project", "openai_api_key"})
    if (not isinstance(secrets, dict) or secrets.keys() != expected
            or any(not re.fullmatch(re.escape(prefix + name) + "-[A-Za-z0-9]{6}", arn)
                   for name, arn in secrets.items())):
        raise ValueError("invalid-pilot-secrets")
    if (armed or alert_topic is not None) and (
            not isinstance(alert_topic, str)
            or not re.fullmatch(f"arn:aws:sns:{REGION}:{account}:written-{deployment}-profile-alerts", alert_topic)):
        raise ValueError("invalid-pilot-alert-topic")


def nova_role(account):
    """Converse only through this account's US Nova Pro inference profile."""
    model = "amazon.nova-pro-v1:0"
    profile = f"arn:aws:bedrock:{REGION}:{account}:inference-profile/us.{model}"
    destinations = [f"arn:aws:bedrock:{region}::foundation-model/{model}"
                    for region in ("us-east-1", "us-east-2", "us-west-2")]
    return role(account, [
        allow("bedrock:InvokeModel", profile),
        allow("bedrock:InvokeModel", destinations,
              Condition={"ArnEquals": {"bedrock:InferenceProfileArn": profile}}),
    ])


def worker_resources(account, vpc, image, secrets, minutes, armed, pool_id=None, *, nova=False, student_sol=False,
                     project=PILOT_PROJECT, pooler=POOLER):
    if (type(nova) is not bool or type(student_sol) is not bool
            or (student_sol and (nova or pool_id is None))):
        raise ValueError("invalid-pilot-model")
    creds = {name.upper(): secrets[name] for name in ("password", "anon")}
    family = profile_dispatch.STUDENT_FAMILY if student_sol else FAMILY
    repo = STUDENT_REPOSITORY if student_sol else REPOSITORY
    if project != PILOT_PROJECT or pooler != POOLER:
        raise ValueError("invalid-profile-binding")
    if student_sol:
        worker = role(account, [])
        worker["Properties"].pop("Policies", None)
        creds.update({name.upper(): secrets[name] for name in ("openai_project", "openai_api_key")})
    else:
        worker = nova_role(account) if nova else us_role(account)
        worker_policy, = worker["Properties"]["Policies"]
        worker_policy["PolicyName"] = "ProfileUSRuntime"
        worker_policy["PolicyDocument"]["Statement"].append(allow("servicequotas:GetServiceQuota", "*"))
    pull = role(account, [
        allow("ecr:GetAuthorizationToken", "*"),
        allow(["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
              f"arn:aws:ecr:{REGION}:{account}:repository/{repo}"),
        allow(["logs:CreateLogStream", "logs:PutLogEvents"], att("WorkerLogs")),
        allow("secretsmanager:GetSecretValue", list(creds.values())),
    ])
    pull["Properties"]["Policies"][0]["PolicyName"] = "ProfilePull"
    if not armed:
        for definition in (worker, pull):
            definition["Properties"].pop("Policies", None)
    env = dict(MODE=NOVA_PIPELINE if nova else PIPELINE, REF=project, POOLER=pooler)
    if student_sol:
        env["MODE"] = "campus-us-sol-breadth"
        env["STUDENT_PROJECT"] = project
        env["STUDENT_SCHEMA"] = "student_private"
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
    if student_sol:
        container["Environment"].extend([
            dict(Name="WRITTEN_STUDENT_SOL", Value="breadth-v1"),
            dict(Name="WRITTEN_STUDENT_CLAIM_REFS", Value="1"),
            dict(Name="WRITTEN_STUDENT_LUNA_WORKERS", Value="4"),
        ])
    return dict(
        Cluster=resource("ECS::Cluster", ClusterName=family),
        WorkerLogs=resource("Logs::LogGroup", RetentionInDays=7),
        Worker=worker, Pull=pull,
        Group=resource("EC2::SecurityGroup", VpcId=vpc, GroupDescription="Written pilot profile egress",
            SecurityGroupEgress=[dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0")
                                 for p in (443, 6543)]),
        Task=resource("ECS::TaskDefinition", Family=family, Cpu="1024", Memory="4096",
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
           max_minutes=45, armed=False, shared_pool=False, pool_id=None, nova=False, student_sol=False,
           pooler=POOLER):
    """Create one stack with no invocation grants by default. Arming never enables the clock."""
    validate(account, project, vpc, subnets, image, secrets, alert_topic, armed, student_sol=student_sol)
    profile_dispatch.limits(max_active, max_minutes, pool_id)
    resources = worker_resources(account, vpc, image, secrets, max_minutes, armed, pool_id,
                                 nova=nova, student_sol=student_sol, project=project, pooler=pooler)
    family = profile_dispatch.STUDENT_FAMILY if student_sol else FAMILY
    route = "armed-student-sol" if student_sol else "armed-pilot"
    variables = dict(PROFILE_TARGET=route if armed else "disabled", PROJECT=project,
                     CLUSTER=att("Cluster"), GROUP=att("Group", "GroupId"), SUBNETS=",".join(subnets),
                     PROFILE_TASK=ref("Task"), DISPATCH_SECRET=secrets["dispatch"],
                     MAX_ACTIVE=str(max_active), MAX_MINUTES=str(max_minutes))
    if pool_id is not None:
        variables["PROFILE_POOL_ID"] = pool_id
    resources.update(dispatch_task.dispatcher_resources(account, variables, [att("Pull"), att("Worker")],
        enabled=False, reserved=armed, armed=armed,
        task_arns=f"arn:aws:ecs:{REGION}:{account}:task/{family}/*"))
    pool.configure(resources, armed=armed, shared_pool=shared_pool)
    if armed:
        resources.update(monitors(alert_topic))
    if student_sol:
        resources["Group"]["Properties"]["GroupDescription"] = "Written student profile egress"
        if armed:
            resources["FailedWorker"]["Properties"]["Targets"][0]["Input"] = json.dumps("Written student profile task failed or stopped.")
    outputs = dict(Cluster=att("Cluster"), Task=ref("Task"), Group=att("Group", "GroupId"),
                   Pull=att("Pull"), Worker=att("Worker"), WorkerLogs=ref("WorkerLogs"),
                   Tick=ref("Tick"), Rule=ref("Heartbeat"), DispatchLogs=ref("Logs"))
    template = dict(AWSTemplateFormatVersion="2010-09-09", Resources=resources,
                    Description="Written pilot, bounded profile dispatch. Schedule disabled.",
                    Outputs={key: dict(Value=value) for key, value in outputs.items()})
    if student_sol:
        template["Description"] = "Written student Sol with bounded worker startup and concurrent photo inference. Schedule disabled."
        template["Metadata"] = {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}}
        resources["Task"]["Metadata"] = {"com.aws.cloudformation.Context": {
            "why": "One student worker can overlap photo requests without launching extra tasks.",
            "must": ["Install the student parallel Luna ledger before enabling concurrent batches.",
                     "Keep the worker family and pool identity bound to the student dispatcher."],
            "mutable": "change-with-constraints",
        }}
    return template


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--arm", action="store_true", help="Render runtime grants. Leave the schedule disabled.")
    model = parser.add_mutually_exclusive_group()
    model.add_argument("--nova", action="store_true", help="Select US Nova Pro for the profile worker.")
    model.add_argument("--student-sol", action="store_true", help="Use the student Sol and Luna event worker.")
    parser.add_argument("--shared-pool", action="store_true", help="Use a DynamoDB lock with --arm.")
    args = parser.parse_args()
    if args.shared_pool and not args.arm:
        parser.error("--shared-pool requires --arm")
    try:
        template = render(armed=args.arm, shared_pool=args.shared_pool, nova=args.nova,
                          student_sol=args.student_sol, **json.load(sys.stdin))
    except (TypeError, ValueError):
        raise SystemExit("Invalid pilot metadata. Check the target, digest, permission and alarm bindings.") from None
    print(json.dumps(template, indent=2))
