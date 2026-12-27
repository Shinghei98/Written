"""Render a single private, digest-bound synthetic corgi portrait rehearsal.

Rendering validates the local source. It never uploads or starts a task.
Copy only the matching synthetic fixture to portrait.jpg in the output Bucket.
Without the explicit WRITTEN_PHOTO_RUN override, ECS only probes the fixture
and model metadata. The marker survives a failure until operator cleanup.
"""
import inspect
import json
from hashlib import sha256
from pathlib import Path
import re
import time

if __name__ == "__main__":
    import sys
    root = Path(__file__).resolve().parents[3]
    sys.path[:0] = [str(root / d) for d in (
        "", "tools", "semantic/src", "aws/campus", "aws/campus/inference", "aws/campus/profile",
        "aws/campus/artflow", "aws/campus/integration", "aws/campus/hosted", "aws/campus/dispatch")]

from aws.campus.dispatch.commands import _launch, _package
from aws.campus.joint import infrastructure, pet_rehearsal
import stacks


def _storage():
    import os
    import re
    from botocore.config import Config
    from botocore.credentials import ContainerProvider
    from botocore.session import Session

    relative = os.environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "")
    if not re.fullmatch(r"/v2/credentials/[a-zA-Z0-9-]{1,128}", relative):
        raise ValueError("task-role")
    credentials = ContainerProvider(environ={
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": relative}).load().get_frozen_credentials()
    if not credentials.token:
        raise ValueError("task-role")
    return Session().create_client(
        "s3", region_name="us-east-1", endpoint_url="https://s3.us-east-1.amazonaws.com",
        aws_access_key_id=credentials.access_key, aws_secret_access_key=credentials.secret_key,
        aws_session_token=credentials.token,
        config=Config(signature_version="s3v4", connect_timeout=8, read_timeout=30,
                      retries={"total_max_attempts": 1}, s3={"addressing_style": "virtual"}))


def _photo_artist(key, report, reference):
    import json
    import pet_artist

    class Portrait(pet_artist.PetArtist):
        def _post(self, path, payload, verify):
            index = len(report["calls"])
            if index >= 3 or payload.get("store") is not False or payload.get("tools"):
                raise PermissionError("request")
            step = ("screen", "paint", "review")[index]
            report["step"] = step
            if step == "paint":
                if (path != "/v1/images/edits" or payload.get("n") != 1
                        or payload.get("model") != "gpt-image-2.6-sunburst"
                        or payload.get("images") != [{"image_url": reference}]):
                    raise PermissionError("portrait-only")
                prompt = payload["prompt"]
            else:
                content = payload["input"][0]["content"]
                if (path != "/v1/responses" or payload.get("model") != "gpt-5.4"
                        or payload["text"]["format"]["name"] != ("pet_source" if index == 0 else "pet_review")
                        or len(content) != (2 if index == 0 else 4)
                        or content[-1] != {"type": "input_image", "image_url": reference}):
                    raise PermissionError("portrait-check")
                payload = dict(payload, max_output_tokens=2048)
                prompt = content[0]["text"]
            if json.loads(prompt.split("\nVisual record: ")[-1]) != "Dog · Corgi · Red":
                raise PermissionError("scope")
            report["calls"].append(step)
            result = super()._post(path, payload, verify)
            if step == "paint":
                report["step"] = "finish"
            if step == "review":
                fields = ("likeness", "clean_cutout", "watercolor", "abstract_style", "readable_at_small_size")
                message, = [item for item in result["output"] if item["type"] == "message"]
                part, = message["content"]
                checks = json.loads(part["text"])
                if result["status"] == "completed" and part["type"] == "output_text" and isinstance(checks, dict):
                    report["reviewChecks"] = {k: checks[k] for k in fields if type(checks.get(k)) is bool}
            return result
    return Portrait(key, report_cutout=lambda code: report.update(cutoutIssue=code))


def _run(report, account, tag, bucket, digest, start):
    import os
    import time
    from contextlib import closing
    from hashlib import sha256
    from io import BytesIO
    from PIL import Image
    import pet_artist

    report.update(step="configuration", calls=[], lane="pet", basis="portrait")
    allowed = {"WRITTEN_PET_API_KEY", "WRITTEN_PHOTO_RUN", "WRITTEN_ORIGIN_FINISHER"}
    if (os.environ.get("AWS_EXECUTION_ENV") != "AWS_ECS_FARGATE"
            or os.environ.get("AWS_REGION") != "us-east-1"
            or any(k.startswith("WRITTEN_") and k not in allowed for k in os.environ)
            or any(k.startswith(("PG", "SUPABASE_", "OPENAI_", "AWS_CONTAINER_CREDENTIALS_FULL_URI",
                                 "AWS_ENDPOINT_URL", "AWS_ACCESS_KEY", "AWS_SECRET_", "AWS_PROFILE"))
                   for k in os.environ)):
        raise ValueError("environment")
    requested = os.environ.get("WRITTEN_PHOTO_RUN")
    if requested is not None and requested != tag:
        raise ValueError("scope")

    def current():
        if not start <= time.time() < start + 7200:
            raise PermissionError("expired")

    current()
    report.update(step="fixture", check=requested is None)
    with closing(_storage()) as storage:
        target = dict(Bucket=bucket, ExpectedBucketOwner=account)
        with closing(storage.get_object(Key="portrait.jpg", **target)["Body"]) as body:
            photo = body.read(8 * 1024 * 1024 + 1)
        if sha256(photo).hexdigest() != digest:
            raise ValueError("fixture")
        reference = pet_artist._url(pet_artist._reference(photo))
        report["step"] = "model-access"
        artist = _photo_artist(os.environ.pop("WRITTEN_PET_API_KEY"), report, reference)
        artist.check_access()
        if report["check"]:
            return

        def store(key, data, mime):
            current()
            storage.put_object(Key=key, Body=data, IfNoneMatch="*", ServerSideEncryption="AES256",
                               ContentType=mime, **target)

        report["step"] = "claim"
        store("started", b"one portrait attempt", "text/plain")
        png = artist.render("Dog · Corgi · Red", photo, current)
        report["step"] = "output"
        with Image.open(BytesIO(png), formats=("PNG",)) as image:
            if (image.size != (512, 512) or image.mode != "RGBA"
                    or image.getchannel("A").getextrema() != (0, 255)):
                raise ValueError("invalid-output")
        if report["calls"] != ["screen", "paint", "review"]:
            raise ValueError("incomplete")
        store("approved.png", png, "image/png")
        report.update(approved=True, pngBytes=len(png), pngSHA256=sha256(png).hexdigest())


def task(account, tag, pet_arn, path, digest):
    import pet_artist
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 8 * 1024 * 1024:
        raise ValueError("Expected one bounded synthetic photo")
    data = path.read_bytes()
    if not re.fullmatch("[a-f0-9]{64}", digest) or sha256(data).hexdigest() != digest:
        raise ValueError("Synthetic fixture digest changed")
    pet_artist._reference(data)
    start = int(time.time())
    base = pet_rehearsal.task(account, tag, pet_arn)
    resources = base["Resources"]
    expires = base["Outputs"]["Expires"]["Value"]
    bucket = f"written-staging-photo-{account}-{tag}"
    resources["Bucket"] = stacks.resource("S3::Bucket", BucketName=bucket,
        PublicAccessBlockConfiguration=dict(BlockPublicAcls=True, BlockPublicPolicy=True,
                                             IgnorePublicAcls=True, RestrictPublicBuckets=True),
        OwnershipControls=dict(Rules=[dict(ObjectOwnership="BucketOwnerEnforced")]),
        BucketEncryption=dict(ServerSideEncryptionConfiguration=[
            dict(ServerSideEncryptionByDefault=dict(SSEAlgorithm="AES256"))]),
        LifecycleConfiguration=dict(Rules=[dict(Status="Enabled", ExpirationInDays=1)]))
    resources["Transport"] = stacks.resource("S3::BucketPolicy", Bucket=stacks.ref("Bucket"),
        PolicyDocument=dict(Version="2012-10-17", Statement=[dict(Effect="Deny", Principal="*",
            Action="s3:*", Resource=[stacks.att("Bucket"), {"Fn::Sub": "${Bucket.Arn}/*"}],
            Condition={"Bool": {"aws:SecureTransport": "false"}})]))
    until = {"DateLessThan": {"aws:CurrentTime": expires}}
    resources["Fixture"] = stacks.role(account, [
        stacks.allow("s3:GetObject", {"Fn::Sub": "${Bucket.Arn}/portrait.jpg"}, Condition=until),
        stacks.allow("s3:PutObject", [{"Fn::Sub": "${Bucket.Arn}/" + key} for key in ("started", "approved.png")],
                     Condition=until)])
    source = "\n".join(inspect.getsource(fn) for fn in (_launch, _storage, _photo_artist, _run))
    source += f"\n_launch({_package(('pet_artist',))!r}, _run, {account!r}, {tag!r}, {bucket!r}, {digest!r}, {start})\n"
    compile(source, "<photo-rehearsal>", "exec")
    if len(source.encode()) > 40000:
        raise ValueError("Command exceeds task budget")
    job = resources["Job"]["Properties"]
    job.update(TaskRoleArn=stacks.att("Fixture"))
    container, = job["ContainerDefinitions"]
    container.update(Command=[source])
    return infrastructure.stacks_phone.template(
        "One temporary Written staging synthetic portrait. No pilot, database or dispatch access.",
        resources, dict(Job=stacks.ref("Job"), Pull=stacks.att("Pull"), Logs=stacks.ref("Logs"),
                        Bucket=stacks.ref("Bucket"), Expires=expires))


if __name__ == "__main__":
    import sys
    print(json.dumps(task(*sys.argv[1:]), separators=(",", ":")))
