"""Generate a dedicated integration image and one-off ECS task without any pilot configuration."""
from hashlib import sha256
import json
import re

import build
from profile_inputs import FILES
import stacks
import stage

MIGRATIONS = (
    "0495_open_profile_test_enrollment", "0500_personality_analysis", "0509_personality_claim_review",
    "0521_single_reader", "0524_sealed_personality_deck", "0530_memories_report_provenance",
    "0532_memory_term_identity", "0535_personality_story_progress", "0536_favourite_claim_feedback",
    "0542_retire_import_storage", "0544_personality_photo_cutoff", "0545_origin_stamp",
    "0546_origin_art", "0547_memory_hometown", "0548_sticker_art",
)
INPUTS = sorted(set(FILES).union(
    (path for path in stage.INPUTS if not path.startswith("aws/")),
    ("supabase/migrations/" + name + ".sql" for name in MIGRATIONS),
    ("aws/campus/integration/Dockerfile", "aws/campus/integration/leases.sql",
     "aws/campus/integration/rehearse.py", "aws/campus/artflow/check.py", "aws/campus/artflow/setup.sql",
     "tools/test_pet_reference.py"),
))


def source():
    return stage.archive_inputs(stage.ROOT, INPUTS)


def registry():
    repo = stacks.foundation()["Resources"]["InferenceImages"]
    repo["Properties"]["RepositoryName"] = stacks.PREFIX + "/integration"
    return stacks.template("Isolated synthetic integration checks. Disposable artifacts.",
                           {"Images": repo}, {"Uri": stacks.att("Images", "RepositoryUri")})


def builder(account, digest, count=None):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Expected the verified archive checksum")
    return build.template(account, {"integration": stacks.registry(account, "integration")},
                          "stage-" + digest[:16], integration=True,
                          encoded=None if count is None else (digest, count))


def task(account, digest, mode="offline"):
    """Only the approved optional Bedrock task needs provider permissions."""
    if mode not in ("offline", "bedrock") or not re.fullmatch("sha256:[a-f0-9]{64}", digest):
        raise ValueError("Expected a verified integration digest and mode")
    image = stacks.registry(account, "integration") + "@" + digest
    region = stacks.REGION
    execution = stacks.role(account, [
        stacks.allow("ecr:GetAuthorizationToken", "*"),
        stacks.allow(["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
                     f"arn:aws:ecr:{region}:{account}:repository/{stacks.PREFIX}/integration"),
        stacks.allow(["logs:CreateLogStream", "logs:PutLogEvents"], stacks.att("Logs")),
    ])
    container = dict(
        Name="integration", Image=image, Essential=True, User="65534:65534",
        EntryPoint=["python", "-B", "aws/campus/integration/rehearse.py"], Command=[mode],
        LinuxParameters={"Capabilities": {"Drop": ["ALL"]}},
        LogConfiguration=dict(LogDriver="awslogs", Options={"awslogs-group": stacks.ref("Logs"),
            "awslogs-region": region, "awslogs-stream-prefix": "check"}))
    props = dict(Cpu="1024", Memory="2048", RequiresCompatibilities=["FARGATE"], NetworkMode="awsvpc",
                 RuntimePlatform=dict(CpuArchitecture="X86_64", OperatingSystemFamily="LINUX"),
                 ExecutionRoleArn=stacks.att("Pull"), ContainerDefinitions=[container])
    resources = dict(Logs=stacks.resource("Logs::LogGroup", RetentionInDays=7), Pull=execution)
    if mode == "bedrock":
        resources["ProfileRole"] = stacks.bedrock_role(account)
        props["TaskRoleArn"] = stacks.att("ProfileRole")
    resources["Job"] = stacks.resource("ECS::TaskDefinition", **props)
    return stacks.template("Written fixed import and two artwork paths. Task-local synthetic PostgreSQL only.",
                           resources, dict(Job=stacks.ref("Job"), Logs=stacks.ref("Logs")))


def request(account, base, job, actual, digest, mode, batch):
    """Reject a substituted entry point, role, artifact or environment before launch."""
    stage.verify_base(account, base)
    expected = task(account, digest, mode)["Resources"]["Job"]["Properties"]
    container, = actual["containerDefinitions"]
    config = expected["ContainerDefinitions"][0]
    arn = job["Job"]
    prefix = f"arn:aws:ecs:{stacks.REGION}:{account}:task-definition/{stacks.PREFIX}-integration-{mode}-Job-"
    if (not re.fullmatch(re.escape(prefix) + r"[a-zA-Z0-9_-]+:[1-9][0-9]*", arn)
            or not re.fullmatch("[0-9a-f]{16}", batch)
            or actual.get("taskDefinitionArn") != arn or actual.get("status") != "ACTIVE"
            or bool(actual.get("taskRoleArn")) != (mode == "bedrock")
            or actual.get("volumes") or container.get("environment") or container.get("secrets")
            or container.get("environmentFiles") or container.get("privileged")
            or container.get("mountPoints")
            or any(container.get(key) != config[key[0].upper() + key[1:]]
                   for key in ("image", "command", "entryPoint", "user", "name"))):
        raise ValueError("Unverified integration task")
    network = dict(subnets=[base["Subnet0"], base["Subnet1"]],
                   securityGroups=[base["Group"]], assignPublicIp="ENABLED")
    return dict(cluster=base["Cluster"], launchType="FARGATE", count=1, taskDefinition=arn,
                networkConfiguration={"awsvpcConfiguration": network}, enableExecuteCommand=False,
                clientToken=f"written-{mode}-integration-{batch}", startedBy=f"written-{batch}")


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--account")
    parser.add_argument("--digest")
    parser.add_argument("--bedrock", action="store_true")
    args = parser.parse_args()
    if (args.digest and not args.account) or (args.bedrock and not args.digest):
        parser.error("An AWS job needs the staging account and a pinned integration digest")
    data = source()
    checksum = sha256(data).hexdigest()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("Use an empty output directory")
    (args.out / "source.zip").write_bytes(data)
    if args.account:
        templates = dict(registry=registry(), build=builder(args.account, checksum))
        if args.digest:
            templates["integration"] = task(args.account, args.digest, "bedrock" if args.bedrock else "offline")
        for key, document in templates.items():
            (args.out / (key + ".json")).write_text(json.dumps(document, indent=2) + "\n")
    print(json.dumps(dict(inputs=len(INPUTS), sha256=checksum, tag="stage-" + checksum[:16])))
