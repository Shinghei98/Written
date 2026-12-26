# Build the context produced by pack_worker.py for Linux x86_64.
# Official python:3.12-slim-trixie, Python 3.12.16 amd64 manifest.
FROM python:3.12-slim-trixie@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1 \
    HOME=/nonexistent AWS_EC2_METADATA_DISABLED=true OMP_THREAD_LIMIT=1

# Pin the Debian package set as well as the image. This signed snapshot is
# used only for installing Tesseract and the English recognition data.
RUN test -x /usr/bin/timeout && test "$(dpkg --print-architecture)" = amd64 \
    && printf '%s\n' 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20261220T000000Z/ trixie main' > /tmp/ocr.list \
    && apt-get -o Dir::Etc::SourceList=/tmp/ocr.list -o Dir::Etc::SourceParts=- update \
    && apt-get -o Dir::Etc::SourceList=/tmp/ocr.list -o Dir::Etc::SourceParts=- install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* /tmp/ocr.list

COPY aws/campus/inference/requirements.txt aws/campus/inference/requirements.txt
COPY aws/campus/profile/requirements.txt aws/campus/profile/requirements-worker.txt aws/campus/profile/
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps -r aws/campus/profile/requirements-worker.txt \
    && python -m pip check

COPY . /app/
ENV PYTHONPATH=/app/aws/campus/profile:/app/aws/campus/inference:/app/tools:/app/semantic/src
USER 65534:65534

# No user data, model requests, queue polling or task credentials at build time.
# Exercise the Linux OCR branch through the same function used for an import.
RUN --network=none python -B - <<'PY'
from hashlib import sha256
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from PIL import Image, ImageDraw, ImageFont
from unittest.mock import patch, Mock
from botocore.auth import SigV4Auth
from botocore.credentials import ContainerProvider
import origin_match, personality_worker, prepare_internal_recall, profile_worker
import bedrock_provider, profile_job, profile_storage, profile_store

if os.getuid() == 0 or any(shutil.which(name) for name in ("swift", "codex", "supabase")):
    raise RuntimeError("Unexpected worker environment")
# Exercise real SDK construction, cleanup and model selection with networking disabled.
from botocore.stub import Stubber
def quota_probe(client, *, photos):
    assert photos
    with Stubber(client) as stub:
        for lane in ("sol", "luna"):
            for code in profile_worker.QUOTAS[lane]:
                stub.add_response("get_service_quota", {"Quota": {"QuotaCode":code, "Value":1.0}},
                                  {"ServiceCode":"bedrock","QuotaCode":code})
        check(client, photos=photos)
        stub.assert_no_pending_responses()
check = profile_worker.quota_check
with patch.object(profile_worker.smoke, "task_credentials", return_value=Mock(
        access_key="test", secret_key="test", token="test")), patch.object(profile_worker, "quota_check", quota_probe):
    profile_worker.preflight(photos=True)
if "US" not in origin_match._country_codes():
    raise RuntimeError("Country table missing")
ca = Path("aws/ingestion/supabase-ca.pem").read_bytes()
if sha256(ca).hexdigest() != "700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7":
    raise RuntimeError("Unexpected database root")
with TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "jpg").mkdir()
    photo = Image.new("RGB", (560, 250), "white")
    draw = ImageDraw.Draw(photo)
    font = ImageFont.load_default(size=54)
    for y in (10, 85, 160):
        draw.text((25, y), "WRITTEN TEST", font=font, fill="black")
    photo.save(root / "jpg" / "check.jpg", quality=95)
    readings = prepare_internal_recall._scan_images(root, [{"file": "check.jpg"}])
    if "WRITTEN" not in " ".join(readings.get("check.jpg", [])).upper():
        raise RuntimeError("Linux OCR failed")
PY
ENTRYPOINT ["python", "-B", "aws/campus/profile/profile_worker.py"]
