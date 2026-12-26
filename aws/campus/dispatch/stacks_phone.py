"""Render independent AWS workers and a scheduled, demand-only launcher."""
import json
import re
from pathlib import Path

import commands
import integrated
import stacks
from stacks import att, ref, resource, allow

HERE = Path(__file__).resolve().parent
DIGEST = json.loads((HERE.parent / "hosted" / "verified.json").read_text())["digest"]
PROJECT = "cijwovvfnudkphjhlvxs"
SCOPE = "com.aws.cloudformation.Context"


def template(why, resources, outputs):
    for r in resources.values():
        r["Metadata"] = {SCOPE: {"why": why, "must": [
            "Bind only to this environment. No incoming public traffic.",
            "Keep the task definitions immutable and limit access to each named secret."]}}
    return dict(Description=why, Metadata={"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
                Resources=resources, Outputs={k: dict(Value=v) for k, v in outputs.items()})


def task(account, vpc, lane, secrets, *, recheck=False):
    """Test assets and synthetic identities are scoped to the isolated project."""
    if lane not in ("pet", "origin", "client") or not re.fullmatch("vpc-[0-9a-f]{17}", vpc):
        raise ValueError("target")
    resources = integrated.task(account, DIGEST)["Resources"]
    props = resources["Job"]["Properties"]
    config, = props["ContainerDefinitions"]
    sources = {"client": {"WRITTEN_TEST_CONFIG": "client"},
               "origin": {"WRITTEN_DATABASE_URL": "origin"},
               "pet": {"WRITTEN_DATABASE_URL": "pet", "WRITTEN_TEST_BROKER": "broker",
                       "WRITTEN_PET_API_KEY": "artist"}}[lane]
    grants = resources["Pull"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    config["Secrets"] = []
    for name, key in sources.items():
        path = "pet" if key == "artist" else "phone-[a-f0-9]{16}/" + key
        prefix = f"arn:aws:secretsmanager:us-east-1:{account}:secret:written/staging/"
        if not re.fullmatch(re.escape(prefix) + path + "-[a-zA-Z0-9]{6}", secrets[key]):
            raise ValueError("wrong secret")
        config["Secrets"].append(dict(Name=name, ValueFrom=secrets[key]))
        grants.append(allow("secretsmanager:GetSecretValue", secrets[key]))
    if recheck and lane != "pet":
        raise ValueError("Pet review only")
    script = commands.client() if lane == "client" else commands.worker(lane, recheck=recheck)
    config.update(EntryPoint=["python", "-B", "-c"], Command=[script])
    props.update(Cpu="512", Memory="1024")
    resources["Network"] = resource("EC2::SecurityGroup", VpcId=vpc,
        GroupDescription="Ephemeral Written replay tasks, no ingress",
        SecurityGroupEgress=[dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0")
                             for p in ([443] if lane == "client" else [443, 5432])])
    return template(f"Written isolated {lane} test with verified hosted image, no task IAM role.",
                    resources, dict(Job=ref("Job"), Pull=att("Pull"), Group=ref("Network"), Logs=ref("Logs")))


def launcher(account, cluster, group, subnets, project, secret, pet, origin, *, enabled=False, reserved=False):
    """Render a disabled schedule unless explicitly armed after deployment checks."""
    region = "us-east-1"
    prefix = f"arn:aws:ecs:{region}:{account}:"
    secret_prefix = f"arn:aws:secretsmanager:{region}:{account}:secret:written/"
    if (type(enabled) is not bool or type(reserved) is not bool or not re.fullmatch("[0-9]{12}", account)
            or not re.fullmatch(re.escape(prefix) + "cluster/[a-zA-Z0-9_-]+", cluster)
            or not re.fullmatch("[a-z0-9]{20}", project)
            or not re.fullmatch(re.escape(secret_prefix) + "[a-zA-Z0-9/_+=.@-]+-[a-zA-Z0-9]{6}", secret)
            or not re.fullmatch("sg-[a-f0-9]{17}", group) or len(set(subnets)) != 2 or len(subnets)!=2
            or any(not re.fullmatch("subnet-[a-f0-9]{17}", s) for s in subnets)
            or pet["Job"] == origin["Job"] or pet["Pull"] == origin["Pull"]):
        raise ValueError("unexpected target")
    for lane in (pet, origin):
        if not re.fullmatch(re.escape(prefix)+"task-definition/[a-zA-Z0-9_-]+:[1-9][0-9]*", lane["Job"]):
            raise ValueError("unversioned task")
        if not re.fullmatch(f"arn:aws:iam::{account}:role/[a-zA-Z0-9_-]+",lane["Pull"]):
            raise ValueError("execution role")
    r = dispatcher_resources(account, cluster, group, subnets, project, secret, pet, origin,
                             enabled=enabled, reserved=reserved, armed=True)
    return template("Written checks hosted sticker demand each minute and starts only the required tasks.",
                    r,dict(Tick=ref("Tick"),Rule=ref("Heartbeat"),Logs=ref("Logs")))


def dispatcher_resources(account, cluster, group, subnets, project, secret, pet, origin, *,
                         enabled, reserved, armed):
    """Use validated replay ARNs or the pilot stack's own CloudFormation references."""
    if not all(type(flag) is bool for flag in (enabled, reserved, armed)) or (enabled and not armed):
        raise ValueError("unexpected dispatcher state")
    variables = dict(PROJECT=project, CLUSTER=cluster, GROUP=group, SUBNETS=",".join(subnets),
                     PET_TASK=pet["Job"], ORIGIN_TASK=origin["Job"], DISPATCH_SECRET=secret)
    r = {"Logs": resource("Logs::LogGroup", RetentionInDays=7)}
    cond = {"ArnEquals":{"ecs:cluster":cluster}}
    grants = [allow("secretsmanager:GetSecretValue",secret),
              allow("ecs:ListTasks","*",Condition=cond),
              allow("ecs:RunTask",[pet["Job"],origin["Job"]],Condition=cond),
              allow("iam:PassRole",[pet["Pull"],origin["Pull"]],
                    Condition={"StringEquals":{"iam:PassedToService":"ecs-tasks.amazonaws.com"}}),
              allow(["logs:CreateLogStream","logs:PutLogEvents"],att("Logs"))]
    r["Role"] = resource("IAM::Role",
        AssumeRolePolicyDocument=dict(Version="2012-10-17", Statement=[dict(
            Effect="Allow",Principal={"Service":"lambda.amazonaws.com"},Action="sts:AssumeRole")]),
        Policies=[dict(PolicyName="LaunchStickers",PolicyDocument=dict(Version="2012-10-17",Statement=grants))])
    r["Tick"] = resource("Lambda::Function", Runtime="python3.12", Handler="index.handler", Timeout=50,
        MemorySize=256, Role=att("Role"), LoggingConfig={"LogGroup":ref("Logs")},
        Environment={"Variables":variables}, Code={"ZipFile":(HERE / "scheduler.py").read_text()})
    if reserved:
        r["Tick"]["Properties"]["ReservedConcurrentExecutions"] = 1
    r["InvokeConfig"] = resource("Lambda::EventInvokeConfig",FunctionName=ref("Tick"),Qualifier="$LATEST",
                                 MaximumRetryAttempts=0,MaximumEventAgeInSeconds=60)
    r["Heartbeat"] = resource("Events::Rule",ScheduleExpression="rate(1 minute)",
        State="ENABLED" if enabled else "DISABLED",
        Targets=[dict(Arn=att("Tick"), Id="Dispatch", Input="{}",
                      RetryPolicy={"MaximumRetryAttempts":0,"MaximumEventAgeInSeconds":60})])
    if armed:
        r["Permit"] = resource("Lambda::Permission", FunctionName=ref("Tick"),Action="lambda:InvokeFunction",
                               Principal="events.amazonaws.com",SourceArn=att("Heartbeat"),SourceAccount=account)
    else:
        # Direct invocation by an operator must be inert too.
        del r["Role"]["Properties"]["Policies"]
        tick = r["Tick"]["Properties"]
        del tick["Environment"]
        tick["Code"] = {"ZipFile": 'def handler(event, context):\n    return {"status": "disabled"}\n'}
    return r
