"""Render the exact staging templates and build context. No credentials or network needed."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile

import build
import stacks

ROOT = Path(__file__).resolve().parents[2]
# Supabase Root 2021, exact public PEM bytes. Never package an appended key or chain.
SUPABASE_CA = "aws/ingestion/supabase-ca.pem"
SUPABASE_CA_SHA256 = "700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7"
INPUTS = (
    "aws/campus/inference/Dockerfile", "aws/campus/inference/Dockerfile.dockerignore",
    "aws/campus/inference/requirements.txt", "aws/campus/inference/smoke.py",
    "aws/campus/worker_components.py", "aws/campus/worker_root.py",
    SUPABASE_CA, "aws/stickers/Dockerfile", "aws/stickers/Dockerfile.dockerignore", "aws/stickers/requirements.txt",
    "tools/sol_wire.py", "tools/origin_art_worker.py", "tools/origin_art.py",
    "tools/finish_origin_art.py", "tools/origin_print.txt", "tools/pet_reference.py",
    "tools/pet_artist.py", "tools/sticker_worker.py", "tools/staging_art.py",
    "Written/Resources/origin-art.json",
    *(f"Written/Assets.xcassets/GardenStamp{city}.imageset/stamp.png"
      for city in ("HongKong", "Tokyo", "Texas", "_CN_changzhou")),
)


def source(root=ROOT):
    return archive_inputs(root, INPUTS)


def archive_inputs(root, inputs):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for relative in sorted(inputs):
            path = root / relative
            if path.is_absolute() and root not in path.parents:
                raise ValueError("Outside build root")
            if path.resolve() != path or not path.is_file():
                raise ValueError("Expected a regular repository file: " + relative)
            info = zipfile.ZipInfo(relative, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            raw = path.read_bytes()
            if relative == SUPABASE_CA and hashlib.sha256(raw).hexdigest() != SUPABASE_CA_SHA256:
                raise ValueError("Unexpected Supabase CA")
            archive.writestr(info, raw, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def verify_base(account, outputs):
    expected = {k: stacks.registry(account, k) for k in stacks.IMAGES}
    for key, uri in expected.items():
        if outputs[key.title() + "Uri"] != uri:
            raise ValueError("Unexpected staging repository")
    prefix = f"arn:aws:ecs:{stacks.REGION}:{account}:cluster/{stacks.PREFIX}-base-"
    if not outputs["Cluster"].startswith(prefix):
        raise ValueError("Expected dedicated staging cluster")
    if not re.fullmatch("sg-[0-9a-f]+", outputs["Group"]):
        raise ValueError("Missing task group")
    subnets = [outputs["Subnet0"], outputs["Subnet1"]]
    if len(set(subnets)) != 2 or not all(re.fullmatch("subnet-[0-9a-f]+", s) for s in subnets):
        raise ValueError("Expected two dedicated subnets")
    return expected


def run_request(account, outputs, tasks, lane, mode, batch):
    verify_base(account, outputs)
    if mode not in ("offline", "live") or lane not in stacks.LANES:
        raise ValueError("Expected a synthetic task")
    job = tasks[lane.title() + "Job"]
    prefix = f"arn:aws:ecs:{stacks.REGION}:{account}:task-definition/{stacks.PREFIX}-{mode}-"
    if not job.startswith(prefix + lane.title() + "Job-") or not re.fullmatch("[a-f0-9]{16}", batch):
        raise ValueError("Unexpected job or batch")
    network = dict(subnets=[outputs["Subnet0"], outputs["Subnet1"]],
                   securityGroups=[outputs["Group"]], assignPublicIp="ENABLED")
    return dict(cluster=outputs["Cluster"], launchType="FARGATE", count=1, taskDefinition=job,
                networkConfiguration={"awsvpcConfiguration": network}, enableExecuteCommand=False,
                clientToken=f"written-{mode}-{lane}-{batch}", startedBy=f"written-{batch}")


def task_result(response, pending):
    """Reject partial, mismatched or nonzero results. Never resubmit a failed job."""
    if response.get("failures"):
        raise ValueError("ECS could not describe a staging task")
    tasks = response.get("tasks", [])
    if len(tasks) != len(pending) or {t["taskArn"] for t in tasks} != set(pending):
        raise ValueError("Expected one result for each task")
    results = {}
    for task in tasks:
        arn = task["taskArn"]
        lane = pending[arn]
        if task["lastStatus"] != "STOPPED":
            continue
        containers = task.get("containers", [])
        results[lane] = (len(containers) == 1 and containers[0].get("name") == lane
                         and containers[0].get("exitCode") == 0)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True, help="dedicated staging account ID")
    parser.add_argument("--out", type=Path, required=True, help="local output directory")
    parser.add_argument("--digests", nargs=2, metavar=("INFERENCE", "ART"))
    parser.add_argument("--live", nargs="+", choices=stacks.LANES)
    parser.add_argument("--pet-secret-arn")
    parser.add_argument("--origin-secret-arn")
    args = parser.parse_args()
    if args.live and not args.digests:
        parser.error("Live tests require exact staging image digests")
    if (args.pet_secret_arn or args.origin_secret_arn) and not args.live:
        parser.error("Offline tasks accept no provider credentials")
    repos = {k: stacks.registry(args.account, k) for k in stacks.IMAGES}
    data = source()
    digest = hashlib.sha256(data).hexdigest()
    tag = "stage-" + digest[:16]
    templates = {"base": stacks.foundation(), "build": build.template(args.account, repos, tag)}
    if args.digests:
        images = {k: repos[k] + "@" + d for k, d in zip(stacks.IMAGES, args.digests)}
        templates["offline"] = stacks.tasks(args.account, images)
        if args.live:
            arns = {"pet": args.pet_secret_arn, "origin": args.origin_secret_arn}
            templates["live"] = stacks.tasks(args.account, images, args.live,
                                              {k: v for k, v in arns.items() if v})
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("Use an empty directory to avoid reusing stale deployment files")
    (args.out / "source.zip").write_bytes(data)
    for key, template in templates.items():
        (args.out / (key + ".json")).write_text(json.dumps(template, indent=2) + "\n")
    print(json.dumps(dict(tag=tag, sha256=digest, inputs=len(INPUTS), templates=list(templates))))


if __name__ == "__main__":
    main()
