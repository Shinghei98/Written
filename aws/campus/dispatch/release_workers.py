"""Render the two pilot task definitions offline. Never schedule or run a task."""
import json
import re
import sys

import stacks_phone
from stacks import REGION, allow, att, ref, resource, role


PILOT_PROJECT = "fwnezkbesjoazlpaflbq"  # Written/AppConfig.swift
REPOSITORY = "written-campus-pilot/stickers"
LANES = ("pet", "origin")


def render(*, account, project, vpc, image, secrets):
    """Take only public deployment identifiers and exact Secrets Manager ARNs."""
    if (project != PILOT_PROJECT or project == stacks_phone.PROJECT
            or not re.fullmatch("[0-9]{12}", account) or not re.fullmatch("vpc-[0-9a-f]{17}", vpc)):
        raise ValueError("expected the pilot deployment target")
    registry = f"{account}.dkr.ecr.{REGION}.amazonaws.com/{REPOSITORY}"
    if (not re.fullmatch(re.escape(registry) + "@sha256:[0-9a-f]{64}", image)
            or image.endswith("@" + stacks_phone.DIGEST)):
        raise ValueError("expected a pinned pilot sticker image")
    prefix = f"arn:aws:secretsmanager:{REGION}:{account}:secret:written/pilot/stickers/"
    paths = {f"{lane}_{kind}": f"{lane}/{kind}" for lane in LANES for kind in ("database", "artist")}
    if (not isinstance(secrets, dict) or secrets.keys() != paths.keys()
            or any(not re.fullmatch(re.escape(prefix + path) + "-[a-zA-Z0-9]{6}", secrets[key])
                   for key, path in paths.items())):
        raise ValueError("expected four dedicated pilot worker secret ARNs")

    resources = {"Network": resource("EC2::SecurityGroup", VpcId=vpc,
        GroupDescription="Written pilot workers, HTTPS and Supabase transaction pooler",
        SecurityGroupEgress=[dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0")
                             for p in (443, 6543)])}
    outputs = {"Group": att("Network", "GroupId")}
    for lane in LANES:
        name = lane.title()
        logs, pull, job = name + "Logs", name + "Pull", name + "Job"
        credentials = {"WRITTEN_DATABASE_URL": secrets[lane + "_database"],
                       "WRITTEN_" + lane.upper() + "_API_KEY": secrets[lane + "_artist"]}
        resources[logs] = resource("Logs::LogGroup", RetentionInDays=7)
        resources[pull] = role(account, [
            allow("ecr:GetAuthorizationToken", "*"),
            allow(["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
                  f"arn:aws:ecr:{REGION}:{account}:repository/{REPOSITORY}"),
            allow(["logs:CreateLogStream", "logs:PutLogEvents"], att(logs)),
            allow("secretsmanager:GetSecretValue", list(credentials.values())),
        ])
        resources[pull]["Properties"]["Policies"][0]["PolicyName"] = "Pull" + name + "Worker"
        container = dict(
            Name=lane, Image=image, Essential=True, User="65534:65534",
            EntryPoint=["python", "-B", "tools/sticker_worker.py"], Command=[lane, "--drain", "1"],
            LinuxParameters={"Capabilities": {"Drop": ["ALL"]}},
            Environment=[dict(Name="SUPABASE_URL", Value=f"https://{project}.supabase.co")],
            Secrets=[dict(Name=k, ValueFrom=v) for k, v in credentials.items()],
            LogConfiguration=dict(LogDriver="awslogs", Options={
                "awslogs-group": ref(logs), "awslogs-region": REGION, "awslogs-stream-prefix": lane}))
        resources[job] = resource("ECS::TaskDefinition", Cpu="512", Memory="1024",
            RequiresCompatibilities=["FARGATE"], NetworkMode="awsvpc", ExecutionRoleArn=att(pull),
            RuntimePlatform=dict(CpuArchitecture="X86_64", OperatingSystemFamily="LINUX"),
            ContainerDefinitions=[container])
        outputs.update({job: ref(job), pull: att(pull), logs: ref(logs)})
    return stacks_phone.template("Written pilot sticker workers, one lease per invocation.", resources, outputs)


if __name__ == "__main__":
    try:
        document = render(**json.load(sys.stdin))
    except (TypeError, ValueError):
        raise SystemExit("Invalid pilot worker metadata. Check the target, image and secret ARNs.") from None
    print(json.dumps(document, indent=2))
