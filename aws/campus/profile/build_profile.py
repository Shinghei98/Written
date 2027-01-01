"""Render a disposable, checksum-locked CodeBuild stack for one staging worker image.

Upload the base64 text of pack_worker.source() in consecutive chunks named
context/part0 through context/partN-1. Use the SHA-256 of the original ZIP.
Delete the chunks before removing the temporary stack. No upload or AWS
request occurs here.
"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import build
    import stacks
finally:
    sys.path.pop(0)


def template(account, digest, count, *, student_sol=False):
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Expected the ZIP SHA-256")
    if type(count) is not int or not 1 <= count <= 32:
        raise ValueError("Expected 1–32 encoded ZIP chunks")
    repos = {key: stacks.registry(account, key) for key in stacks.IMAGES}
    doc = build.template(account, repos, "stage-" + digest[:16], encoded=(digest, count))
    resources = doc["Resources"]
    # Keep the short-lived private bucket, restricted chunk reads, account
    # and region checks, digest check and extraction from the shared builder.
    # Narrow the write policy before replacing the image build and push steps.
    policy, = resources["BuildRole"]["Properties"]["Policies"]
    push, = [s for s in policy["PolicyDocument"]["Statement"] if "ecr:PutImage" in s["Action"]]
    push["Resource"] = [f"arn:aws:ecr:{stacks.REGION}:{account}:repository/{stacks.PREFIX}/inference"]
    source = resources["Project"]["Properties"]["Source"]
    spec = json.loads(source["BuildSpec"])
    commands = spec["phases"]["build"]["commands"]
    start = commands.index("export DOCKER_BUILDKIT=1")
    if source["Type"] != "NO_SOURCE" or commands[start - 1] != "cd context" or not any(
            digest + "  source.zip" in cmd and "sha256sum -c -" in cmd for cmd in commands[:start]):
        raise ValueError("Unverified base build recipe")
    image = repos["inference"] + ":profile-" + digest
    registry = image.split("/", 1)[0]
    commands[start + 1:] = [
        f"docker build --platform linux/amd64 -f aws/campus/profile/Dockerfile -t {image} .",
        f"docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges "
        f"--entrypoint python {image} -B -c 'import os, profile_worker, profile_job, profile_store; "
        "assert os.geteuid() == 65534'",
        f"aws ecr get-login-password --region {stacks.REGION} | docker login --username AWS --password-stdin {registry}",
        f"docker push {image}",
    ]
    if student_sol:
        # Docker Hub can rate-limit the shared CodeBuild egress address. Use
        # the same official Python digest on ECR Public. Keep the original
        # archive bytes and Dockerfile-specific ignore list intact.
        commands[start + 1:start + 2] = [
            "test \"$(grep -Ec '^FROM python:[^ ]+@sha256:[0-9a-f]{64} AS ' aws/campus/profile/Dockerfile)\" = 2",
            "sed 's|^FROM python:|FROM public.ecr.aws/docker/library/python:|' "
            'aws/campus/profile/Dockerfile > "$tmp/Student.Dockerfile"',
            'cp aws/campus/profile/Dockerfile.dockerignore "$tmp/Student.Dockerfile.dockerignore"',
            f'docker build --platform linux/amd64 -f "$tmp/Student.Dockerfile" -t {image} .',
        ]
    source["BuildSpec"] = json.dumps(spec)
    doc["Description"] = "Written temporary staging profile worker image build."
    resources["Project"]["Metadata"]["com.aws.cloudformation.Context"]["why"] = "Build one staging profile worker"
    doc["Outputs"]["Image"] = {"Value": image}
    if student_sol:
        # Dedicated build project, log group, trust policy and repository.
        # The ZIP is the only build input, no credentials or account records.
        doc = json.loads(json.dumps(doc).replace(stacks.PREFIX + "/inference", "written-campus-student/profile")
                         .replace(stacks.PREFIX+"-build-", "written-campus-student-build-"))
        doc["Description"] = "Written temporary student Sol profile worker image build."
        doc["Resources"]["Project"]["Metadata"]["com.aws.cloudformation.Context"]["why"] = "Build one student Sol worker"
    return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--student-sol",action="store_true")
    args = parser.parse_args()
    print(json.dumps(template(args.account, args.digest, args.count,student_sol=args.student_sol), separators=(",", ":")))
