"""Render a staging-only profile task definition. This never registers or launches a task."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import stacks
finally:
    sys.path.pop(0)


def us_role(account):
    """Only the two US system profiles and their exact destination model ARNs."""
    source = f"arn:aws:bedrock:{stacks.REGION}:{account}:"
    profiles, statements = [], []
    # Runtime may check InvokeModel before a streaming request is dispatched.
    stream = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    for model, action in (("openai.gpt-6.1-sol", stream), ("openai.gpt-6-luna", "bedrock:InvokeModel")):
        profile = source + "inference-profile/us." + model
        profiles.append(profile)
        statements.append(stacks.allow(action, profile))
        destinations = [f"arn:aws:bedrock:{r}::foundation-model/{model}"
                        for r in ("us-east-1", "us-east-2", "us-west-2")]
        statements.append(stacks.allow(action, destinations, Condition={
            "ArnEquals": {"bedrock:InferenceProfileArn": profile}}))
    statements.append(stacks.allow(stream, source + "project/default",
        Condition={"ArnEquals": {"bedrock:ModelArn": profiles}}))
    return stacks.role(account, statements)


def template(account, digest, project, pooler, password_arn, anon_arn, vpc, *, pipeline="campus-v1"):
    region = stacks.REGION
    base = f"arn:aws:secretsmanager:{region}:{account}:secret:written/staging/profile/"
    secrets = {"PASSWORD": password_arn, "ANON": anon_arn}
    if not (re.fullmatch(r"[0-9]{12}", account) and re.fullmatch("sha256:[0-9a-f]{64}", digest)
            and re.fullmatch("[a-z0-9]{20}", project) and re.fullmatch("vpc-[a-f0-9]{17}", vpc)
            and re.fullmatch(r"aws-[0-9]+-us-east-1[.]pooler[.]supabase[.]com", pooler)
            and all(re.fullmatch(re.escape(base + k.lower()) + "-[a-zA-Z0-9]{6}", v)
                    for k, v in secrets.items())):
        raise ValueError("invalid staging profile parameters")
    if pipeline not in {"campus-v1", "campus-us-sol61"}:
        raise ValueError("invalid staging pipeline")
    runtime = us_role(account) if pipeline == "campus-us-sol61" else stacks.bedrock_role(account)
    runtime["Properties"]["Policies"][0]["PolicyDocument"]["Statement"].append(
        stacks.allow("servicequotas:GetServiceQuota", "*"))
    pull = stacks.role(account, [
        stacks.allow("ecr:GetAuthorizationToken", "*"),
        stacks.allow(["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
                     f"arn:aws:ecr:{region}:{account}:repository/{stacks.PREFIX}/inference"),
        stacks.allow(["logs:CreateLogStream", "logs:PutLogEvents"], stacks.att("Logs")),
        stacks.allow("secretsmanager:GetSecretValue", list(secrets.values())),
    ])
    env = {"MODE":pipeline, "REF":project, "POOLER":pooler}
    definition = dict(
        Name="profile", Image=stacks.registry(account,"inference")+"@"+digest,
        Essential=True, User="65534:65534", StopTimeout=120,
        EntryPoint=["python", "-B", "aws/campus/profile/profile_worker.py"],
        Environment=[dict(Name="WRITTEN_PROFILE_"+k, Value=v) for k, v in env.items()],
        Secrets=[dict(Name="WRITTEN_PROFILE_"+k, ValueFrom=v) for k, v in secrets.items()],
        LinuxParameters={"Capabilities":{"Drop":["ALL"]}},
        LogConfiguration=dict(LogDriver="awslogs", Options={"awslogs-group":stacks.ref("Logs"),
            "awslogs-region":region,"awslogs-stream-prefix":"profile"}))
    resources = dict(
        Logs=stacks.resource("Logs::LogGroup", RetentionInDays=7),
        Pull=pull, Worker=runtime,
        Group=stacks.resource("EC2::SecurityGroup", VpcId=vpc,
            GroupDescription="Ephemeral profile job HTTPS and TLS database pooler",
            SecurityGroupEgress=[dict(IpProtocol="tcp",FromPort=p,ToPort=p,CidrIp="0.0.0.0/0")
                                 for p in (443,6543)]),
        Task=stacks.resource("ECS::TaskDefinition", Cpu="1024", Memory="4096", NetworkMode="awsvpc",
            RequiresCompatibilities=["FARGATE"], RuntimePlatform=dict(CpuArchitecture="X86_64",
            OperatingSystemFamily="LINUX"), ExecutionRoleArn=stacks.att("Pull"),
            TaskRoleArn=stacks.att("Worker"), ContainerDefinitions=[definition]))
    # No schedule or service. Activation and spending remain separate from stack creation.
    return dict(AWSTemplateFormatVersion="2010-09-09", Resources=resources,
                Description="Written staged AWS profile worker for explicitly authorized synthetic imports.",
                Outputs=dict(Task=dict(Value=stacks.ref("Task")), Group=dict(Value=stacks.att("Group","GroupId")),
                             Logs=dict(Value=stacks.ref("Logs"))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("account","digest","project","pooler","password-arn","anon-arn","vpc"):
        parser.add_argument("--"+flag, required=True)
    parser.add_argument("--pipeline", choices=("campus-v1", "campus-us-sol61"), default="campus-v1")
    print(json.dumps(template(**vars(parser.parse_args()))))
