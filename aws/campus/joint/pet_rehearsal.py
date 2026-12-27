"""Render one short-lived, queue-free Fargate check of the fictional corgi.

Rendering has no network effects. Only the ECS execution role reads the staging
artist secret. The default task performs two model metadata checks and exits.
"""
from datetime import datetime, timezone
import inspect
import json
import re
import time

from aws.campus.dispatch.commands import _launch, _package
from aws.campus.joint import infrastructure
from aws.campus.joint.artwork import _artist
import integrated
import stacks


def _run(report, tag, start):
    import os
    import time
    from io import BytesIO
    from PIL import Image

    report.update(step="configuration", calls=[], lane="pet")
    allowed = {"WRITTEN_PET_API_KEY", "WRITTEN_CORGI_RUN", "WRITTEN_ORIGIN_FINISHER"}
    if (os.environ.get("AWS_EXECUTION_ENV") != "AWS_ECS_FARGATE"
            or os.environ.get("AWS_REGION") != "us-east-1"
            or any(k.startswith("WRITTEN_") and k not in allowed for k in os.environ)
            or any(k.startswith(("PG", "SUPABASE_", "OPENAI_", "AWS_CONTAINER_CREDENTIALS_"))
                   for k in os.environ)):
        raise ValueError("environment")
    requested = os.environ.get("WRITTEN_CORGI_RUN")
    if requested is not None and requested != tag:
        raise ValueError("scope")

    def current():
        if not start <= time.time() < start + 7200:
            raise PermissionError("expired")

    current()
    report.update(step="model-access", check=requested is None)
    artist = _artist("pet", True, os.environ.pop("WRITTEN_PET_API_KEY"), report)
    artist.check_access()
    if report["check"]:
        return
    png = artist.render("Dog · Corgi · Red", None, current)
    report["step"] = "output"
    with Image.open(BytesIO(png), formats=("PNG",)) as image:
        if (image.size != (512, 512) or image.mode != "RGBA"
                or image.getchannel("A").getextrema() != (0, 255)):
            raise ValueError("invalid-output")
    report.update(approved=True, pngBytes=len(png))


def task(account, tag, pet_arn):
    if not re.fullmatch("[a-f0-9]{8}", tag):
        raise ValueError("invalid run tag")
    credential = infrastructure.arn(account, pet_arn, "pet")
    start = int(time.time())
    expiry = datetime.fromtimestamp(start + 7200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    source = "\n".join(inspect.getsource(fn) for fn in (_launch, _artist, _run))
    source += f"\n_launch({_package(('pet_artist',))!r}, _run, {tag!r}, {start})\n"
    compile(source, "<corgi>", "exec")
    resources = integrated.task(account, infrastructure.ART_IMAGE)["Resources"]
    resources["Logs"]["Properties"]["RetentionInDays"] = 1
    policy, = resources["Pull"]["Properties"]["Policies"]
    policy["PolicyDocument"]["Statement"].append(stacks.allow(
        "secretsmanager:GetSecretValue", credential, Condition={"DateLessThan": {"aws:CurrentTime": expiry}}))
    job = resources["Job"]["Properties"]
    job.update(Cpu="512", Memory="1024")
    container, = job["ContainerDefinitions"]
    container.update(Name="pet", EntryPoint=["python", "-B", "-c"], Command=[source],
                     Secrets=[dict(Name="WRITTEN_PET_API_KEY", ValueFrom=credential)])
    return infrastructure.stacks_phone.template(
        "Written staging only. One fictional pet with bounded diagnostics, no queue or image storage.",
        resources, dict(Job=stacks.ref("Job"), Pull=stacks.att("Pull"), Logs=stacks.ref("Logs"), Expires=expiry))


if __name__ == "__main__":
    import sys
    account, tag, pet_arn = sys.argv[1:]
    print(json.dumps(task(account, tag, pet_arn), separators=(",", ":")))
