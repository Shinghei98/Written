"""Render a temporary native PostgreSQL rehearsal. Does not create or start anything."""
import base64
import hashlib
import json
import lzma
from pathlib import Path

import rehearse_admission as rehearsal


def payload():
    # No repository checkout, credentials or sample files. Generate only the
    # disposable SQL setup used by the same local test.
    token, scripts = rehearsal.fixture()
    compact = ["\n".join(s.strip() for s in sql.splitlines() if not s.lstrip().startswith("--"))
               for sql in scripts]
    files = [Path(rehearsal.__file__).read_text(), [token, compact]]
    raw = json.dumps(files, separators=(",", ":")).encode()
    return base64.b64encode(lzma.compress(raw, preset=9)).decode(), hashlib.sha256(raw).hexdigest()


def buildspec():
    encoded, digest = payload()
    # CodeBuild caps inline buildspecs at 25,600 bytes. Keep the remainder
    # in small plaintext fixture chunks, separate from the project command.
    parts = [dict(Name=f"FIXTURE_{i}", Type="PLAINTEXT", Value=encoded[j:j+3600])
             for i, j in enumerate(range(18500, len(encoded), 3600))]
    deps = """set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
if ! test -x /usr/lib/postgresql/16/bin/pg_ctl || ! /usr/bin/python3 -IB -c 'import psycopg'; then
    apt_opts=(-o Acquire::Retries=2)
    if test -f /etc/apt/sources.list.d/ubuntu.sources; then
        apt_opts+=(-o Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources -o Dir::Etc::sourceparts=-)
    fi
    apt-get -qq "${apt_opts[@]}" update
    apt-get -qq "${apt_opts[@]}" install -y --no-install-recommends postgresql-16 python3-psycopg
fi
/usr/lib/postgresql/16/bin/pg_ctl --version
/usr/bin/python3 -IB -c 'import psycopg, sys; print(sys.version, psycopg.__version__)'"""
    commands = """set -euo pipefail
cd /tmp
export RESULT
RESULT=$(runuser -u nobody -- env -i PATH=/usr/bin:/bin TAIL="PARTS" /usr/bin/python3 -IB - --pg-bin /usr/lib/postgresql/16/bin <<'PYTHON'
import asyncio, base64, hashlib, json, lzma, os, runpy, tempfile
from pathlib import Path
data=lzma.decompress(base64.b64decode('PAYLOAD'+os.environ.pop('TAIL'), validate=True))
if hashlib.sha256(data).hexdigest() != 'DIGEST':
    raise ValueError('unexpected fixture digest')
source, fixture=json.loads(data)
with tempfile.TemporaryDirectory(dir='/tmp') as temp:
    script=Path(temp)/'rehearse.py'
    script.write_text(source)
    asyncio.run(runpy.run_path(str(script))['main'](fixture))
PYTHON
)
printf '%s\\n' "$RESULT"
test -n "$RESULT" """
    commands = commands.replace("PARTS", "".join("$" + part["Name"] for part in parts))
    commands = commands.replace("PAYLOAD", encoded[:18500]).replace("DIGEST", digest)
    spec = dict(version="0.2", env={"shell": "bash", "exported-variables": ["RESULT"]},
                phases={"install": {"commands": [deps]}, "build": {"commands": [commands]}})
    inline = json.dumps(spec, separators=(",", ":"))
    if len(inline.encode()) > 25600:
        raise ValueError("inline buildspec exceeds CodeBuild limit")
    return inline, parts


def render():
    spec, chunks = buildspec()
    trust = dict(Effect="Allow", Principal={"Service": "codebuild.amazonaws.com"},
                 Action="sts:AssumeRole", Condition={
                     "StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}},
                     "ArnEquals": {"aws:SourceArn": {"Fn::Sub":
                         "arn:aws:codebuild:${AWS::Region}:${AWS::AccountId}:project/${AWS::StackName}"}}})
    logging = dict(Effect="Allow", Action=["logs:CreateLogStream", "logs:PutLogEvents"],
                   Resource={"Fn::GetAtt": ["Logs", "Arn"]})
    resources = {
        "Logs": dict(Type="AWS::Logs::LogGroup", Properties=dict(RetentionInDays=1)),
        "Runner": dict(Type="AWS::IAM::Role", Properties=dict(
            AssumeRolePolicyDocument=dict(Version="2012-10-17", Statement=[trust]),
            Policies=[dict(PolicyName="OnlyDrillLog", PolicyDocument=dict(
                Version="2012-10-17", Statement=[logging]))])),
        "Burst": dict(Type="AWS::CodeBuild::Project", Properties=dict(
            Name={"Ref": "AWS::StackName"}, ServiceRole={"Fn::GetAtt": ["Runner", "Arn"]},
            Visibility="PRIVATE", BadgeEnabled=False, ConcurrentBuildLimit=1,
            TimeoutInMinutes=10, QueuedTimeoutInMinutes=5,
            Source=dict(Type="NO_SOURCE", BuildSpec=spec),
            Artifacts=dict(Type="NO_ARTIFACTS"),
            Environment=dict(Type="LINUX_CONTAINER", ComputeType="BUILD_GENERAL1_SMALL",
                             Image="aws/codebuild/standard:8.0", ImagePullCredentialsType="CODEBUILD",
                             EnvironmentVariables=chunks, PrivilegedMode=False),
            LogsConfig=dict(CloudWatchLogs=dict(Status="ENABLED", GroupName={"Ref": "Logs"})))),
    }
    for name, why, constraint in (
        ("Logs", "Diagnose environment and validation failures", "Delete with the temporary stack."),
        ("Runner", "Let this project write its temporary log", "No application permissions."),
        ("Burst", "Test concurrent admission using local SQL", "No live connections, source checkout or artifacts."),
    ):
        resources[name]["Metadata"] = {"com.aws.cloudformation.Context": {"why": why, "must": [constraint]}}
    template = dict(AWSTemplateFormatVersion="2010-09-09",
                    Description="Disposable 1,000-user Written admission and retry test with synthetic records.",
                    Metadata={"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
                    Resources=resources)
    body = json.dumps(template, separators=(",", ":"))
    if len(body.encode()) > 51200:
        raise ValueError("template exceeds inline limit")
    return body


if __name__ == "__main__":
    print(render())
