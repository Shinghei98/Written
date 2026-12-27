"""Render a disposable pull-only CodeBuild project. No SDK or network required.

Use --local for a bash script that inspects the same pre-pulled digests without
an AWS session. Both modes export stopped containers and never start a worker.
"""
import argparse
import json
from pathlib import Path
import re

from stacks import REGION, allow, att, ref, resource


HERE = Path(__file__).resolve().parent
REPOS = {lane: "written-campus-pilot/" + lane for lane in ("profile", "stickers")}


def script(account, record, *, pull):
    if not re.fullmatch("[0-9]{12}", account) or record["mode"] != "closed":
        raise ValueError("Expected the pilot account and closed release record")
    registry = f"{account}.dkr.ecr.{REGION}.amazonaws.com"
    commands = [
        "set -euo pipefail",
        'work=$(mktemp -d)',
        'container=""',
        'cleanup() { if [ -n "$container" ]; then docker rm -v "$container" >/dev/null; fi; '
        'rm -rf "$work"; }',
        "trap cleanup EXIT",
        'cat > "$work/inspect.py" <<\'PYTHON\'\n' + (HERE / "worker_components.py").read_text() + "PYTHON",
        'cat > "$work/native.py" <<\'PYTHON\'\n' + (HERE / "native_inventory.py").read_text() + "PYTHON",
    ]
    if pull:
        commands += [
            f'test "$AWS_REGION" = "{REGION}"',
            f'test "$(aws sts get-caller-identity --query Account --output text)" = "{account}"',
            'export DOCKER_CONFIG="$work/docker"',
            'mkdir -m 700 "$DOCKER_CONFIG"',
            f"aws ecr get-login-password --region {REGION} | docker login --username AWS --password-stdin {registry}",
        ]
    for lane, repo in REPOS.items():
        digest = record["stacks"][lane]["worker_image"]
        if not re.fullmatch("sha256:[0-9a-f]{64}", digest):
            raise ValueError("Expected the immutable " + lane + " manifest digest")
        commands += [f'image="{registry}/{repo}@{digest}"']
        if pull:
            commands += ['docker pull --platform linux/amd64 "$image" >/dev/null']
        commands += [
            # docker export excludes volume contents. Fail closed if a new image adds any.
            'test "$(docker image inspect --format \'{{json .Config.Volumes}}\' "$image")" = null',
            'container=$(docker create --pull never --platform linux/amd64 --network none --read-only '
            '--cap-drop ALL --security-opt no-new-privileges --entrypoint /bin/false "$image")',
            'docker export "$container" > "$work/image.tar"',
            f'echo "Inspecting {lane} {digest}"',
            f'python3 -IB "$work/inspect.py" --export {lane} --candidate < "$work/image.tar"',
            f'python3 -IB "$work/native.py" --check-tools --worker {lane} < "$work/image.tar"',
            'docker rm -v "$container" >/dev/null',
            'container=""',
        ]
    return "\n".join(commands) + "\n"


def template(account, record):
    spec = {"version": "0.2", "env": {"shell": "bash"},
            "phases": {"build": {"commands": [script(account, record, pull=True)]}}}
    trust = dict(Effect="Allow", Principal={"Service": "codebuild.amazonaws.com"},
                 Action="sts:AssumeRole", Condition={
                     "StringEquals": {"aws:SourceAccount": account},
                     "ArnEquals": {"aws:SourceArn": {"Fn::Sub":
                         f"arn:aws:codebuild:{REGION}:{account}:project/${{AWS::StackName}}"}}})
    policies = [
        allow(["logs:CreateLogStream", "logs:PutLogEvents"], att("Logs")),
        allow("ecr:GetAuthorizationToken", "*", Condition={"StringEquals": {"aws:RequestedRegion": REGION}}),
        allow(["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
              [f"arn:aws:ecr:{REGION}:{account}:repository/{repo}" for repo in REPOS.values()]),
    ]
    resources = {
        "Logs": resource("Logs::LogGroup", RetentionInDays=1),
        "Inspector": resource("IAM::Role", AssumeRolePolicyDocument=dict(Version="2012-10-17", Statement=[trust]),
                              Policies=[dict(PolicyName="ReadImages", PolicyDocument=dict(
                                  Version="2012-10-17", Statement=policies))]),
        "Project": resource("CodeBuild::Project", Name=ref("AWS::StackName"), ServiceRole=att("Inspector"),
                            Visibility="PRIVATE", BadgeEnabled=False, ConcurrentBuildLimit=1,
                            TimeoutInMinutes=10, QueuedTimeoutInMinutes=5,
                            Source=dict(Type="NO_SOURCE", BuildSpec=json.dumps(spec)),
                            Artifacts=dict(Type="NO_ARTIFACTS"),
                            Environment=dict(Type="LINUX_CONTAINER", ComputeType="BUILD_GENERAL1_SMALL",
                                             Image="aws/codebuild/standard:8.0", ImagePullCredentialsType="CODEBUILD",
                                             PrivilegedMode=False),
                            LogsConfig=dict(CloudWatchLogs=dict(Status="ENABLED", GroupName=ref("Logs")))),
    }
    for key, why, must in (
        ("Logs", "Record component checks for both images", "Delete with the temporary stack."),
        ("Inspector", "Pull the two worker images", "No registry writes, task execution or application secrets."),
        ("Project", "Inventory the release files", "Never start a container or override the build instructions."),
    ):
        resources[key]["Metadata"] = {"com.aws.cloudformation.Context": {"why": why, "must": [must]}}
    return dict(AWSTemplateFormatVersion="2010-09-09",
                Description="Temporary offline inspection of two immutable Written worker images.",
                Metadata={"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
                Resources=resources, Outputs={k: {"Value": ref(k)} for k in ("Project", "Logs")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--local", action="store_true")
    args = parser.parse_args()
    record = json.loads((HERE / "pilot-closed.json").read_text())
    if args.local:
        print(script(args.account, record, pull=False), end="")
    else:
        print(json.dumps(template(args.account, record), separators=(",", ":")))
