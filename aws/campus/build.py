"""Disposable CodeBuild project. Remove source.zip and delete this stack after the build."""
import json
import re

import stacks
from stacks import REGION, allow, att, ref, resource


def _buildspec(account, repos, tag):
    # Keep the recipe in CloudFormation. Do not run a buildspec from the source archive.
    registry = next(iter(repos.values())).split("/", 1)[0]
    if "integration" in repos:
        target = repos["integration"] + ":" + tag
        builds = [f"docker build --platform linux/amd64 -f aws/campus/integration/Dockerfile -t {target} .",
                  f"docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges {target} offline"]
    else:
        builds = [
            f"docker build --platform linux/amd64 -f aws/campus/inference/Dockerfile -t {repos['inference']}:{tag} .",
            f"docker build --platform linux/amd64 -f aws/stickers/Dockerfile -t {repos['art']}:{tag} .",
        ]
    commands = [
        "set -euo pipefail",
        f'test "$AWS_REGION" = "{REGION}"',
        f'test "$(aws sts get-caller-identity --region {REGION} --query Account --output text)" = "{account}"',
        "export DOCKER_BUILDKIT=1",
        *builds,
        # Complete all offline checks before registry authentication.
        f"aws ecr get-login-password --region {REGION} | docker login --username AWS --password-stdin {registry}",
        *(f"docker push {repos[key]}:{tag}" for key in repos),
    ]
    return json.dumps(dict(version="0.2", env=dict(shell="bash"), phases=dict(build=dict(commands=commands))), indent=2)


def template(account, repos, tag, *, encoded=None, integration=False):
    keys = ("integration",) if integration else stacks.IMAGES
    if repos != {key: stacks.registry(account, key) for key in keys}:
        raise ValueError("Expected both repositories from the staging foundation")
    if not re.fullmatch(r"stage-[0-9a-f]{16}", tag):
        raise ValueError("Expected a unique staging tag")
    project = f"{stacks.PREFIX}-build-{tag}"
    trust = dict(Effect="Allow", Principal={"Service": "codebuild.amazonaws.com"}, Action="sts:AssumeRole",
                 Condition={"StringEquals": {"aws:SourceAccount": account},
                            "ArnEquals": {"aws:SourceArn": f"arn:aws:codebuild:{REGION}:{account}:project/{project}"}})
    pushes = [f"arn:aws:ecr:{REGION}:{account}:repository/{stacks.PREFIX}/{key}" for key in keys]
    policy = [
        allow(["s3:GetBucketAcl", "s3:GetBucketLocation"], att("Bucket")),
        allow(["s3:GetObject", "s3:GetObjectVersion"], {"Fn::Sub": "${Bucket.Arn}/source.zip"}),
        allow(["logs:CreateLogStream", "logs:PutLogEvents"], att("BuildLogs")),
        allow("ecr:GetAuthorizationToken", "*", Condition={"StringEquals": {"aws:RequestedRegion": REGION}}),
        allow(["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
               "ecr:CompleteLayerUpload", "ecr:BatchGetImage", "ecr:PutImage"], pushes),
    ]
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
        "BuildLogs": resource("Logs::LogGroup", LogGroupName=f"/aws/codebuild/{project}", RetentionInDays=1),
        "BuildRole": resource("IAM::Role", AssumeRolePolicyDocument=dict(Version="2012-10-17", Statement=[trust]),
            Policies=[dict(PolicyName="WrittenBuild", PolicyDocument=dict(Version="2012-10-17", Statement=policy))]),
        "Project": resource("CodeBuild::Project",
            Name=project, ServiceRole=att("BuildRole"), Visibility="PRIVATE", BadgeEnabled=False,
            ConcurrentBuildLimit=1, TimeoutInMinutes=20, QueuedTimeoutInMinutes=5,
            Source=dict(Type="S3", Location={"Fn::Sub": "${Bucket}/source.zip"},
                        BuildSpec=_buildspec(account, repos, tag)),
            Artifacts=dict(Type="NO_ARTIFACTS"),
            Environment=dict(Type="LINUX_CONTAINER", ComputeType="BUILD_GENERAL1_SMALL",
                             Image="aws/codebuild/standard:8.0", ImagePullCredentialsType="CODEBUILD",
                             PrivilegedMode=True),
            LogsConfig=dict(CloudWatchLogs=dict(Status="ENABLED", GroupName=ref("BuildLogs")))),
    }
    if encoded is not None:
        # For text-only transports. Verify the whole zip before unpacking any source.
        digest, count = encoded
        if (not re.fullmatch("[a-f0-9]{64}", digest) or tag != "stage-" + digest[:16]
                or type(count) is not int or not 1 <= count <= 32):
            raise ValueError("Unexpected source digest or part count")
        keys = [f"context/part{i}" for i in range(count)]
        policy[1] = allow("s3:GetObject", [{"Fn::Sub": "${Bucket.Arn}/" + key} for key in keys])
        config = resources["Project"]["Properties"]
        config["Environment"]["EnvironmentVariables"] = [dict(Name="SOURCE_BUCKET", Value=ref("Bucket"))]
        spec = json.loads(config["Source"]["BuildSpec"])
        # Keep the account and region guards ahead of the first S3 read.
        spec["phases"]["build"]["commands"][3:3] = [
            'tmp=$(mktemp -d)',
            'cd "$tmp"',
            *(f'aws s3api get-object --bucket "$SOURCE_BUCKET" --key {key} --expected-bucket-owner {account} part{i} >/dev/null'
              for i, key in enumerate(keys)),
            "cat " + " ".join(f"part{i}" for i in range(count)) + " | base64 --decode >source.zip",
            f"echo '{digest}  source.zip' | sha256sum -c -",
            "unzip -q source.zip -d context",
            "cd context",
        ]
        config["Source"] = dict(Type="NO_SOURCE", BuildSpec=json.dumps(spec))
    return stacks.template("Written temporary build for synthetic checks.", resources,
                           dict(Bucket=ref("Bucket"), Project=ref("Project")))
