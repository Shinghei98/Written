"""Ephemeral AWS test task for a single synthetic job in the isolated replay project."""
from hashlib import sha256
import json
import ssl
from pathlib import Path
import re
from uuid import UUID

import integrated
import stacks
import stage


CA = "aws/ingestion/supabase-ca.pem"
CA_FINGERPRINT = "807025ad50d4ed219d2c9c7d299c004f824eb00cf7f65afef607d07b72e6cafa"
INPUTS = (CA, "aws/campus/hosted/Dockerfile", "aws/campus/hosted/bridge.py",
          "aws/campus/integration/rehearse.py", "aws/campus/artflow/check.py")
PARENT = json.loads(Path(__file__).with_name("integration").joinpath("verified.json").read_text())["digest"]


def source():
    # Supabase Root 2021 is a public trust anchor. Reject appended certificates and keys.
    pem = (stage.ROOT / CA).read_text(encoding="ascii")
    der = ssl.PEM_cert_to_DER_cert(pem)
    if pem.strip() != ssl.DER_cert_to_PEM_cert(der).strip() or sha256(der).hexdigest() != CA_FINGERPRINT:
        raise ValueError("Unexpected Supabase CA")
    return stage.archive_inputs(stage.ROOT, INPUTS)


def builder(account, digest):
    if not re.fullmatch("sha256:[0-9a-f]{64}", PARENT):
        raise ValueError("Invalid parent")
    template = integrated.builder(account, digest, 1)
    resources = template["Resources"]
    policy = resources["BuildRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    push, = [s for s in policy if "ecr:PutImage" in s["Action"]]
    push["Action"].append("ecr:GetDownloadUrlForLayer")
    src = resources["Project"]["Properties"]["Source"]
    spec = json.loads(src["BuildSpec"])
    commands = spec["phases"]["build"]["commands"]
    login, = [c for c in commands if c.startswith("aws ecr get-login-password ")]
    build, = [c for c in commands if c.startswith("docker build ")]
    commands.remove(login)
    index = commands.index(build)
    parent = stacks.registry(account, "integration") + "@" + PARENT
    commands[index:index+1] = [login, build.replace("-f aws/campus/integration/Dockerfile",
                                                    f"--build-arg PARENT={parent} -f aws/campus/hosted/Dockerfile")]
    src["BuildSpec"] = json.dumps(spec)
    return template


def task(account, digest, *, project, job, secret, vpc):
    """Only a staging replay secret is permitted. No cloud access for the process."""
    secret_prefix = f"arn:aws:secretsmanager:{stacks.REGION}:{account}:secret:written/staging/replay-"
    if not (re.fullmatch("[a-z]{20}", project) and str(UUID(job)) == job and UUID(job).version == 4
            and re.fullmatch(re.escape(secret_prefix + UUID(job).hex[:16]) + "-[a-zA-Z0-9]{6}", secret)
            and re.fullmatch("vpc-[a-f0-9]{17}", vpc)):
        raise ValueError("Invalid replay task settings")
    resources = integrated.task(account, digest)["Resources"]
    container, = resources["Job"]["Properties"]["ContainerDefinitions"]
    env = dict(HOST="aws-0-us-east-1.pooler.supabase.com", PROJECT=project, JOB=job)
    container.update(EntryPoint=["python", "-B"], Command=["aws/campus/hosted/bridge.py"],
                     Environment=[dict(Name="WRITTEN_TEST_" + k, Value=v) for k, v in env.items()],
                     Secrets=[dict(Name="WRITTEN_TEST_PASSWORD", ValueFrom=secret)])
    policy = resources["Pull"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    policy.append(stacks.allow("secretsmanager:GetSecretValue", secret))
    resources["Network"] = stacks.resource("EC2::SecurityGroup", VpcId=vpc,
        GroupDescription="Single synthetic job over HTTPS and verified PostgreSQL TLS",
        SecurityGroupEgress=[dict(IpProtocol="tcp", FromPort=p, ToPort=p, CidrIp="0.0.0.0/0")
                             for p in (443, 5432)])
    return stacks.template("Written synthetic replay job with a temporary pooler identity.", resources,
                           dict(Job=stacks.ref("Job"), Logs=stacks.ref("Logs"), Group=stacks.att("Network","GroupId")))
