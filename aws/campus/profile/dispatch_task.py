"""Render the one-minute profile dispatcher. No deployment is performed."""
from pathlib import Path
import re

import profile_dispatch
from stacks import allow, att, ref, resource


def template(account, cluster, group, subnets, project, secret, task, execution_role,
             task_role=None, *, enabled=False, reserved=False):
    """Use deployed ARNs for one immutable ECS revision and its exact role(s).

    The schedule stays disabled until explicitly enabled. Set reserved=True
    when Lambda account concurrency permits a reservation of one.
    """
    roles = [execution_role] if task_role is None else [execution_role, task_role]
    if (type(enabled) is not bool or type(reserved) is not bool
            or not re.fullmatch("[0-9]{12}", account)
            or not cluster.startswith(f"arn:aws:ecs:{profile_dispatch.REGION}:{account}:cluster/")
            or not isinstance(subnets, (list, tuple)) or len(subnets) != 2
            or len(set(roles)) != len(roles)
            or any(not re.fullmatch(f"arn:aws:iam::{account}:role/[A-Za-z0-9_+=,.@-]+", role)
                   for role in roles)):
        raise ValueError("invalid-staging-target")
    variables = dict(PROJECT=project, CLUSTER=cluster, GROUP=group, SUBNETS=",".join(subnets),
                     PROFILE_TASK=task, DISPATCH_SECRET=secret)
    profile_dispatch.settings(variables)
    resources = dispatcher_resources(account, variables, roles, enabled=enabled, reserved=reserved, armed=True)
    outputs = dict(Tick=ref("Tick"), Rule=ref("Heartbeat"), Logs=ref("Logs"), Role=att("Role"))
    return dict(AWSTemplateFormatVersion="2010-09-09",
                Description="Written staging profile dispatch for explicitly admitted jobs only.",
                Resources=resources, Outputs={k: dict(Value=v) for k, v in outputs.items()})


def dispatcher_resources(account, variables, roles, *, enabled, reserved, armed, task_arns=None):
    """Accept validated staging ARNs or same-stack pilot references."""
    target = {"ArnEquals": {"ecs:cluster": variables["CLUSTER"]}}
    statements = [
        allow("secretsmanager:GetSecretValue", variables["DISPATCH_SECRET"]),
        allow("ecs:ListTasks", "*", Condition=target),
        allow("ecs:RunTask", variables["PROFILE_TASK"], Condition=target),
        allow("iam:PassRole", roles, Condition={"StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}}),
    ] if armed else []
    if armed and task_arns:
        statements.append(allow(["ecs:DescribeTasks", "ecs:StopTask"], task_arns, Condition=target))
    statements.append(allow(["logs:CreateLogStream", "logs:PutLogEvents"], att("Logs")))
    trust = dict(Effect="Allow", Principal={"Service":"lambda.amazonaws.com"}, Action="sts:AssumeRole")
    role = resource("IAM::Role", AssumeRolePolicyDocument=dict(Version="2012-10-17", Statement=[trust]),
                    Policies=[dict(PolicyName="LaunchProfile",
                                   PolicyDocument=dict(Version="2012-10-17", Statement=statements))])
    tick = resource("Lambda::Function", Runtime="python3.12", Handler="index.handler", Timeout=50,
                    MemorySize=256, Role=att("Role"), LoggingConfig=dict(LogGroup=ref("Logs")),
                    Environment=dict(Variables=variables),
                    Code={"ZipFile":Path(__file__).with_name("profile_dispatch.py").read_text()})
    if reserved:
        tick["Properties"]["ReservedConcurrentExecutions"] = 1
    retry = dict(MaximumRetryAttempts=0, MaximumEventAgeInSeconds=60)
    resources = dict(
        Logs=resource("Logs::LogGroup", RetentionInDays=7), Role=role, Tick=tick,
        InvokeConfig=resource("Lambda::EventInvokeConfig", FunctionName=ref("Tick"), Qualifier="$LATEST", **retry),
        Heartbeat=resource("Events::Rule", ScheduleExpression="rate(1 minute)",
                           State="ENABLED" if enabled else "DISABLED",
                           Targets=[dict(Arn=att("Tick"), Id="Dispatch", Input="{}", RetryPolicy=retry)]))
    if armed:
        resources["Permit"] = resource("Lambda::Permission", FunctionName=ref("Tick"), Action="lambda:InvokeFunction",
            Principal="events.amazonaws.com", SourceArn=att("Heartbeat"), SourceAccount=account)
    return resources
