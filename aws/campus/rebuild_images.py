"""Render an isolated rebuild of both campus candidates without any AWS calls.

Use pack_pilot.py to generate the source.zip and its SHA-256. Put that binary
in the temporary Bucket as source.zip. For text-only transports, pass --parts N
and split the archive's base64 text into context/part0 through context/partN-1.
Start the output Project once without overrides. Record both immutable manifests
and their fresh ECR findings before deleting the objects and the stack.
"""
import argparse
import json
from pathlib import Path
import re

from stacks import REGION, allow, att, ref, resource, template as stack


HERE = Path(__file__).resolve().parent
WORKERS = {"profile": "aws/campus/profile/Dockerfile", "stickers": "aws/stickers/Dockerfile"}


def build_script(account, digest, keys, repos):
    registry = f"{account}.dkr.ecr.{REGION}.amazonaws.com"
    commands = [
        "set -euo pipefail",
        'umask 077',
        f'test "$AWS_REGION" = "{REGION}"',
        f'test "$(aws sts get-caller-identity --region {REGION} --query Account --output text)" = "{account}"',
        'work=$(mktemp -d)',
        'container=""',
        'cleanup() { if [ -n "$container" ]; then docker rm -v "$container" >/dev/null; fi; '
        'rm -rf "$work"; }',
        "trap cleanup EXIT",
        'cd "$work"',
        'export DOCKER_CONFIG="$work/docker" DOCKER_BUILDKIT=1',
        'mkdir "$DOCKER_CONFIG"',
    ]
    binary = keys == ["source.zip"]
    for n, key in enumerate(keys):
        dest = "source.zip" if binary else f"part{n}"
        commands.append(f'aws s3api get-object --region {REGION} --bucket "$SOURCE_BUCKET" '
                        f'--key {key} --expected-bucket-owner {account} {dest} >/dev/null')
    if not binary:
        commands.append("cat " + " ".join(f"part{i}" for i in range(len(keys))) + " | base64 --decode >source.zip")
    commands += [
        f"echo '{digest}  source.zip' | sha256sum -c -",
        "(umask 022 && unzip -q source.zip -d context)",
        'cat > inspect.py <<\'PYTHON\'\n' + (HERE / "worker_components.py").read_text() + "PYTHON",
        'cat > native.py <<\'PYTHON\'\n' + (HERE / "native_inventory.py").read_text() + "PYTHON",
    ]
    for lane, recipe in WORKERS.items():
        name = f"{registry}/{repos[lane]}:{digest}"
        user = "65534:65534"
        commands += [
            f"echo 'Candidate {lane} {digest}'",
            f"docker build --platform linux/amd64 --pull --no-cache -t {name} "
            f"-f context/{lane}/{recipe} context/{lane}",
            f'image="{name}"',
            'test "$(docker image inspect --format \'{{.Os}}/{{.Architecture}}\' "$image")" = linux/amd64',
            'test "$(docker image inspect --format \'{{.Config.User}}\' "$image")" = ' + user,
            'test "$(docker image inspect --format \'{{json .Config.Volumes}}\' "$image")" = null',
            'container=$(docker create --pull never --platform linux/amd64 --network none --read-only '
            '--cap-drop ALL --security-opt no-new-privileges --entrypoint /bin/false "$image")',
            'docker export "$container" > image.tar',
            f'python3 -IB inspect.py --export {lane} --candidate < image.tar',
            f'python3 -IB native.py --check-tools --worker {lane} < image.tar',
            'docker rm -v "$container" >/dev/null',
            'container=""',
            'rm image.tar',
        ]
    commands.append(f"aws ecr get-login-password --region {REGION} | docker login --username AWS "
                    f"--password-stdin {registry}")
    for lane in WORKERS:
        commands.append(f"docker push {registry}/{repos[lane]}:{digest}")
    return "\n".join(commands) + "\n"


def template(account, digest, run, parts=None):
    if not re.fullmatch("[0-9]{12}", account) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Expected a 12-digit account and a full SHA-256 digest")
    if not re.fullmatch("[0-9a-f]{8}", run):
        raise ValueError("Expected an unused eight-character hex run identifier")
    if parts is not None and (type(parts) is not int or not 1 <= parts <= 64):
        raise ValueError("Expected 1 to 64 base64 parts")
    keys = ["source.zip"] if parts is None else [f"context/part{i}" for i in range(parts)]
    repos = {lane: f"written-campus-staging/rebuild-{run}/{lane}" for lane in WORKERS}
    trust = dict(Effect="Allow", Principal={"Service": "codebuild.amazonaws.com"},
                 Action="sts:AssumeRole", Condition={
                     "StringEquals": {"aws:SourceAccount": account},
                     "ArnEquals": {"aws:SourceArn": {"Fn::Sub":
                         f"arn:aws:codebuild:{REGION}:{account}:project/${{AWS::StackName}}"}}})
    policy = [
        allow("s3:GetObject", [{"Fn::Sub": "${Bucket.Arn}/" + key} for key in keys]),
        allow(["logs:CreateLogStream", "logs:PutLogEvents"], att("Logs")),
        allow("ecr:GetAuthorizationToken", "*", Condition={"StringEquals": {"aws:RequestedRegion": REGION}}),
        allow(["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
               "ecr:CompleteLayerUpload", "ecr:BatchGetImage", "ecr:PutImage"],
              [att(lane.title() + "Repo") for lane in WORKERS]),
    ]
    spec = dict(version="0.2", env=dict(shell="bash"), phases=dict(build=dict(
        commands=[build_script(account, digest, keys, repos)])))
    resources = {
        "Bucket": resource("S3::Bucket",
            PublicAccessBlockConfiguration=dict(BlockPublicAcls=True, BlockPublicPolicy=True,
                                                IgnorePublicAcls=True, RestrictPublicBuckets=True),
            OwnershipControls=dict(Rules=[dict(ObjectOwnership="BucketOwnerEnforced")]),
            BucketEncryption=dict(ServerSideEncryptionConfiguration=[
                dict(ServerSideEncryptionByDefault=dict(SSEAlgorithm="AES256"))]),
            LifecycleConfiguration=dict(Rules=[dict(Status="Enabled", ExpirationInDays=1)])),
        "Transport": resource("S3::BucketPolicy", Bucket=ref("Bucket"),
            PolicyDocument=dict(Version="2012-10-17", Statement=[
                dict(Effect="Deny", Principal="*", Action="s3:*",
                     Resource=[att("Bucket"), {"Fn::Sub": "${Bucket.Arn}/*"}],
                     Condition={"Bool": {"aws:SecureTransport": "false"}})])),
        "Logs": resource("Logs::LogGroup", RetentionInDays=1),
        "BuildRole": resource("IAM::Role", AssumeRolePolicyDocument=dict(Version="2012-10-17", Statement=[trust]),
                              Policies=[dict(PolicyName="CandidateBuild", PolicyDocument=dict(
                                  Version="2012-10-17", Statement=policy))]),
        "Project": resource("CodeBuild::Project", Name=ref("AWS::StackName"), ServiceRole=att("BuildRole"),
                            Visibility="PRIVATE", BadgeEnabled=False, ConcurrentBuildLimit=1,
                            TimeoutInMinutes=20, QueuedTimeoutInMinutes=5,
                            Source=dict(Type="NO_SOURCE", BuildSpec=json.dumps(spec)),
                            Artifacts=dict(Type="NO_ARTIFACTS"),
                            Environment=dict(Type="LINUX_CONTAINER", ComputeType="BUILD_GENERAL1_SMALL",
                                             Image="aws/codebuild/standard:8.0", ImagePullCredentialsType="CODEBUILD",
                                             EnvironmentVariables=[dict(Name="SOURCE_BUCKET", Value=ref("Bucket"))],
                                             PrivilegedMode=True),
                            LogsConfig=dict(CloudWatchLogs=dict(Status="ENABLED", GroupName=ref("Logs")))),
    }
    outputs = {key: ref(key) for key in ("Bucket", "Project", "Logs")}
    for lane, name in repos.items():
        key = lane.title() + "Repo"
        resources[key] = resource("ECR::Repository", RepositoryName=name, ImageTagMutability="IMMUTABLE",
                                  EncryptionConfiguration={"EncryptionType": "AES256"},
                                  ImageScanningConfiguration={"ScanOnPush": True}, EmptyOnDelete=True)
        outputs[key] = ref(key)
    return stack("Written temporary candidate build and registry scans only.", resources, outputs)


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--account", required=True)
    arg.add_argument("--digest", required=True)
    arg.add_argument("--run", required=True)
    arg.add_argument("--parts", type=int)
    print(json.dumps(template(**vars(arg.parse_args())), separators=(",", ":")))
