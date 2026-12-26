"""One Fargate job for one isolated replay sticker. No task role or queue polling."""
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import UUID
import zlib

import integrated
import stacks
import stage


HOSTED = Path(__file__).with_name("hosted")
DIGEST = json.loads((HOSTED / "verified.json").read_text())["digest"]


def artist_source(lane):
    """Bundle only the selected, local production artist with the pinned test image."""
    module = {"origin": "origin_art_worker", "pet": "pet_artist"}[lane]
    raw = (HOSTED.parents[2] / "tools" / (module + ".py")).read_bytes()
    compile(raw, module, "exec")
    digest = sha256(raw).hexdigest()
    data = b64encode(zlib.compress(raw, 9)).decode("ascii")
    return f"""import base64, hashlib, importlib.util, sys, tempfile, zlib
from pathlib import Path
artist_bytes = zlib.decompress(base64.b64decode({data!r}, validate=True))
artist_sha = hashlib.sha256(artist_bytes).hexdigest()
if artist_sha != {digest!r}:
    raise RuntimeError("artist-source")
with tempfile.TemporaryDirectory() as package:
    source_path = Path(package) / "{module}.py"
    source_path.write_bytes(artist_bytes)
    sys.path.insert(0, package)
    try:
        if {module!r} in sys.modules or Path(importlib.util.find_spec({module!r}).origin) != source_path:
            raise RuntimeError("unexpected-artist")
        artist_module = importlib.import_module({module!r})
    finally:
        sys.path.pop(0)
del artist_bytes
"""


def command(*, s3=False, proof=False, live_lane=None):
    """Only trusted source goes in the definition. ECS injects credentials."""
    parts = ["sticker_lane.py", "sticker_job.py"]
    if s3:
        parts.insert(1, "sticker_s3.py")
    if proof:
        parts = ["sticker_proof.py"]
    source = "\n".join((HOSTED / name).read_text(encoding="utf-8") for name in parts)
    if live_lane and not proof:
        source = artist_source(live_lane) + source
    compile(source, "<sticker-task>", "exec")
    return source


def task(account, digest, *, lane, project, job, secret, vpc, artist=None, s3=False, proof=False, controls=False):
    """Use precisely the verified hosted image and one job-specific database login."""
    if (digest != DIGEST or lane not in ("pet", "origin")
            or not re.fullmatch("[a-z]{20}", project) or not re.fullmatch("vpc-[a-f0-9]{17}", vpc)):
        raise ValueError("Invalid sticker task settings")
    uid = UUID(job)
    if str(uid) != job or uid.version != 4:
        raise ValueError("Expected a canonical v4 sticker job")
    prefix = f"arn:aws:secretsmanager:{stacks.REGION}:{account}:secret:written/staging/"
    suffix = "-[a-zA-Z0-9]{6}"
    if not re.fullmatch(re.escape(f"{prefix}sticker-{lane}-{uid.hex[:16]}") + suffix, secret):
        raise ValueError("Expected the sticker job's temporary secret")
    if proof and (not s3 or artist is not None):
        raise ValueError("Proof requires isolated S3 without model access")
    if controls == "pet-recheck-v1":
        if lane != "pet" or s3 or not artist:
            raise ValueError("Recheck requires a hosted live pet run")
    elif controls is not False and (controls is not True or lane != "origin" or s3 or not artist):
        raise ValueError("Controls require a hosted live city run")
    if s3 and not artist and not proof:
        raise ValueError("Only live synthetic jobs can use private S3 delivery")
    secrets = [dict(Name="WRITTEN_TEST_OUTPUTS" if s3 else "WRITTEN_TEST_PASSWORD", ValueFrom=secret)]
    if artist is not None:
        if not re.fullmatch(re.escape(prefix + lane) + suffix, artist):
            raise ValueError("Expected only this lane's staging artist")
        secrets.append(dict(Name=f"WRITTEN_{lane.upper()}_API_KEY", ValueFrom=artist))

    resources = integrated.task(account, digest)["Resources"]
    container, = resources["Job"]["Properties"]["ContainerDefinitions"]
    env = dict(HOST="aws-0-us-east-1.pooler.supabase.com", PROJECT=project, JOB=job,
               LANE=lane, MODE="live" if artist else "fixture")
    if s3:
        env = dict(JOB=job, LANE=lane, MODE="proof" if proof else "s3-live")
    if controls:
        env["CONTROLS"] = "city-v1" if controls is True else controls
    script = command(s3=s3, proof=proof, live_lane=lane if artist else None)
    container.update(EntryPoint=["python", "-B", "-c"], Command=[script], Secrets=secrets,
                     Environment=[dict(Name="WRITTEN_TEST_" + k, Value=v) for k, v in env.items()])
    grants = resources["Pull"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    grants.extend(stacks.allow("secretsmanager:GetSecretValue", s["ValueFrom"]) for s in secrets)
    resources["Network"] = stacks.resource("EC2::SecurityGroup", VpcId=vpc,
        GroupDescription="One isolated sticker job over HTTPS and verified PostgreSQL TLS",
        SecurityGroupEgress=[dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0")
                             for p in ((443,) if s3 else (443, 5432))])
    return stacks.template("Written synthetic sticker job with a temporary pooler identity.", resources,
                           dict(Job=stacks.ref("Job"), Logs=stacks.ref("Logs"),
                                Group=stacks.att("Network", "GroupId")))


def _matches(actual, expected, value_key):
    """Order is insignificant for ECS environment and secret lists. Duplicates are invalid."""
    return sorted((v["name"], v[value_key]) for v in actual) == sorted(
        (v["Name"], v[value_key[0].upper() + value_key[1:]]) for v in expected)


def request(account, base, outputs, actual, digest, batch, *, lane, project, job, secret, vpc, artist=None, s3=False, proof=False, controls=False):
    """Validate the full DescribeTaskDefinition against the requested job before calling RunTask."""
    stage.verify_base(account, base)
    resources = task(account, digest, lane=lane, project=project, job=job, secret=secret,
                     vpc=vpc, artist=artist, s3=s3, proof=proof, controls=controls)["Resources"]
    props = resources["Job"]["Properties"]
    config, = props["ContainerDefinitions"]
    prefix = f"{stacks.PREFIX}-stickers-{lane}-"
    family = f"arn:aws:ecs:{stacks.REGION}:{account}:task-definition/{prefix}Job-"
    pull = f"arn:aws:iam::{account}:role/{prefix}Pull-"
    arn = outputs["Job"]
    container, = actual["containerDefinitions"]
    if (not re.fullmatch(re.escape(family) + r"[a-zA-Z0-9_-]+:[1-9][0-9]*", arn)
            or not re.fullmatch(re.escape(pull) + r"[a-zA-Z0-9_-]+", actual.get("executionRoleArn", ""))
            or not re.fullmatch("[0-9a-f]{16}", batch)
            or not re.fullmatch("sg-[0-9a-f]+", outputs["Group"]) or outputs["Group"] == base["Group"]
            or actual.get("taskDefinitionArn") != arn or actual.get("status") != "ACTIVE"
            or actual.get("taskRoleArn") or actual.get("volumes")
            or actual.get("networkMode") != "awsvpc" or actual.get("requiresCompatibilities") != ["FARGATE"]
            or actual.get("cpu") != props["Cpu"] or actual.get("memory") != props["Memory"]
            or any(container.get(k) for k in ("environmentFiles", "privileged", "mountPoints", "volumesFrom",
                                             "repositoryCredentials", "workingDirectory", "dockerSecurityOptions"))
            or any(container.get(k) != config[k[0].upper() + k[1:]]
                   for k in ("image", "command", "entryPoint", "user", "name", "essential"))
            or container.get("linuxParameters", {}).get("capabilities", {}).get("drop") != ["ALL"]
            or container.get("linuxParameters", {}).get("capabilities", {}).get("add")
            or not _matches(container.get("environment", []), config["Environment"], "value")
            or not _matches(container.get("secrets", []), config["Secrets"], "valueFrom")):
        raise ValueError("Unverified sticker task")
    logs = container.get("logConfiguration", {})
    options = dict(config["LogConfiguration"]["Options"], **{"awslogs-group": outputs["Logs"]})
    if logs.get("logDriver") != "awslogs" or logs.get("options") != options or logs.get("secretOptions"):
        raise ValueError("Unverified sticker logs")
    network = dict(subnets=[base["Subnet0"], base["Subnet1"]],
                   securityGroups=[outputs["Group"]], assignPublicIp="ENABLED")
    return dict(cluster=base["Cluster"], launchType="FARGATE", count=1, taskDefinition=arn,
                networkConfiguration={"awsvpcConfiguration": network}, enableExecuteCommand=False,
                clientToken=f"written-sticker-{lane}-{batch}", startedBy=f"written-{batch}")
