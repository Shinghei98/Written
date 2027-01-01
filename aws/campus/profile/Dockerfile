# Build the context produced by pack_worker.py for Linux x86_64.
# Official python:3.12-slim-trixie, Python 3.12.16 amd64 manifest.
FROM python:3.12-slim-trixie@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd AS ocr-builder
WORKDIR /build
# Debian's general purpose OCR package also pulls in network and archive
# parsers. Use the same Debian source, including its patches, for local OCR.
RUN <<'SH'
set -eu
test "$(dpkg --print-architecture)" = amd64
export DEBIAN_FRONTEND=noninteractive
cat > /tmp/worker.list <<'SOURCES'
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://snapshot.debian.org/archive/debian/20261225T000000Z/ trixie main
deb-src [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://snapshot.debian.org/archive/debian/20261225T000000Z/ trixie main
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://snapshot.debian.org/archive/debian-security/20261225T000000Z/ trixie-security main
SOURCES
apt_worker() {
    apt-get -o Dir::Etc::SourceList=/tmp/worker.list -o Dir::Etc::SourceParts=- "$@"
}
apt_worker -o APT::Update::Error-Mode=any update
apt_worker -y --no-install-recommends --no-remove install cmake g++ make pkg-config dpkg-dev \
    autoconf autoconf-archive automake libtool libjpeg62-turbo-dev libpng-dev zlib1g-dev
apt_worker source --only-source leptonlib=1.84.1-4 tesseract=5.5.0-1
SH

# Keep the normal Leptonica ABI with only JPEG, PNG and zlib as external
# image libraries. Headers and development tools stay in this build stage.
RUN --network=none <<'SH'
set -eu
cd /build/leptonlib-1.84.1
test "$(dpkg-parsechangelog -S Version)" = 1.84.1-4
export DEB_BUILD_MAINT_OPTIONS=hardening=+all
export CFLAGS="$(dpkg-buildflags --get CFLAGS) -g0"
export CPPFLAGS="$(dpkg-buildflags --get CPPFLAGS)"
export LDFLAGS="$(dpkg-buildflags --get LDFLAGS)"
lib=/usr/lib/x86_64-linux-gnu
autoreconf -fi
./configure --enable-option-checking=fatal --prefix=/usr --libdir="$lib" \
    --enable-shared --disable-static --disable-programs --with-jpeg --with-libpng --with-zlib \
    --without-giflib --without-libtiff --without-libopenjpeg --without-libwebp --without-libwebpmux
make -j2
make install
test "$(pkg-config --modversion lept)" = 1.84.1
readelf -d "$lib/libleptonica.so.6" > /build/lept.dynamic
for dep in libjpeg.so.62 libpng16.so.16 libz.so.1; do
    grep -F "[$dep]" /build/lept.dynamic
done
if grep -E 'NEEDED.*(libtiff|libopenjp|libwebp|libgif)' /build/lept.dynamic; then exit 1; fi
pkg=/build/lept-package
mkdir -p "$pkg$lib" "$pkg/DEBIAN"
cp -a "$lib"/libleptonica.so.6* "$pkg$lib/"
install -Dm644 debian/copyright "$pkg/usr/share/doc/written-leptonica6/copyright"
install -Dm644 leptonica-license.txt "$pkg/usr/share/doc/written-leptonica6/leptonica-license.txt"
cat > "$pkg/DEBIAN/control" <<'CONTROL'
Package: written-leptonica6
Source: leptonlib (1.84.1-4)
Version: 1.84.1-4+written1
Architecture: amd64
Maintainer: Written build <build@written.invalid>
Depends: libc6, libjpeg62-turbo, libpng16-16t64, zlib1g
Conflicts: libleptonica6
Description: Leptonica runtime for Written JPEG recognition
CONTROL
dpkg-deb --root-owner-group --build "$pkg" /build/lept.deb
SH

# Build offline. Register the local package so the source version, licenses
# and binary remain available to Debian inventory tools in the final image.
RUN --network=none <<'SH'
set -eu
cd /build/tesseract-5.5.0
test "$(dpkg-parsechangelog -S Version)" = 5.5.0-1
export DEB_BUILD_MAINT_OPTIONS=hardening=+all
export CXXFLAGS="$(dpkg-buildflags --get CXXFLAGS) $(dpkg-buildflags --get CPPFLAGS) -g0"
export LDFLAGS="$(dpkg-buildflags --get LDFLAGS)"
cmake -S . -B /build/ocr -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
    -DSW_BUILD=OFF -DBUILD_TRAINING_TOOLS=OFF -DBUILD_TESTS=OFF -DOPENMP_BUILD=OFF \
    -DENABLE_NATIVE=OFF -DDISABLE_ARCHIVE=ON -DDISABLE_CURL=ON -DGRAPHICS_DISABLED=ON -DDISABLE_TIFF=ON
cmake --build /build/ocr --target tesseract --parallel 2
pkg=/build/package
install -Dm755 /build/ocr/bin/tesseract "$pkg/usr/bin/tesseract"
install -Dm644 debian/copyright "$pkg/usr/share/doc/written-tesseract-ocr/copyright"
mkdir -p "$pkg/DEBIAN"
cat > "$pkg/DEBIAN/control" <<'CONTROL'
Package: written-tesseract-ocr
Source: tesseract (5.5.0-1)
Version: 5.5.0-1+written2
Architecture: amd64
Maintainer: Written build <build@written.invalid>
Depends: libc6, libgcc-s1, libstdc++6, written-leptonica6 (= 1.84.1-4+written1), tesseract-ocr-eng
Description: English OCR for local Written profile images
CONTROL
dpkg-deb --root-owner-group --build "$pkg" /build/ocr.deb
SH

FROM python:3.12-slim-trixie@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd AS runtime-builder
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1 \
    HOME=/nonexistent AWS_EC2_METADATA_DISABLED=true OMP_THREAD_LIMIT=1 \
    TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata

# Keep Debian signature and expiry checks enabled for both fixed snapshots.
RUN <<'SH'
set -eu
test "$(dpkg --print-architecture)" = amd64
export DEBIAN_FRONTEND=noninteractive
cat > /tmp/worker.list <<'SOURCES'
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://snapshot.debian.org/archive/debian/20261225T000000Z/ trixie main
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://snapshot.debian.org/archive/debian-security/20261225T000000Z/ trixie-security main
SOURCES
apt_worker() {
    apt-get -o Dir::Etc::SourceList=/tmp/worker.list -o Dir::Etc::SourceParts=- "$@"
}
apt_worker -o APT::Update::Error-Mode=any update
apt_worker -y --no-install-recommends --no-remove --with-new-pkgs upgrade
apt_worker -y --no-install-recommends --no-remove install libjpeg62-turbo libpng16-16t64 libstdc++6 tesseract-ocr-eng
test -x /usr/bin/timeout
# Read the signed snapshot's word list in the builder. The worker needs both
# common words and capitalized exclusions, without a spelling service.
cd /tmp
apt_worker download wamerican
dpkg-deb --extract wamerican_*.deb /tmp/words
rm -rf /var/lib/apt/lists/* /tmp/worker.list
SH
RUN --network=none --mount=type=bind,from=ocr-builder,source=/build/ocr.deb,target=/tmp/ocr.deb \
    --mount=type=bind,from=ocr-builder,source=/build/lept.deb,target=/tmp/lept.deb \
    dpkg -i /tmp/lept.deb /tmp/ocr.deb && tesseract --version

COPY aws/campus/inference/requirements.txt aws/campus/inference/requirements.txt
COPY aws/campus/profile/requirements.txt aws/campus/profile/requirements-worker.txt aws/campus/profile/
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps -r aws/campus/profile/requirements-worker.txt \
    && python -m pip check

# Only the hash-checked native encoder and public data enter the worker.
# Do not install tiktoken's registry, download helpers or credential lookup.
RUN python -m pip download --no-cache-dir --only-binary=:all: --no-deps --dest /tmp/encoder tiktoken==0.14.0
ADD --checksum=sha256:446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d \
    https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken /tmp/vocabulary
COPY . /app/
RUN --network=none python -IB - <<'PY'
from pathlib import Path
from io import BytesIO
import gzip, shutil, sys, zipfile
root = Path("/app/aws/private_sol")
profile = Path("/app/aws/campus/profile")
sys.path.insert(0, str(root))
import local_counter as counter
wheel, = Path("/tmp/encoder").glob("*.whl")
payload = counter.verified(wheel, "7896eea257fe497a2b7134474d909156c6744ce8da35bce88011a960e008aa0d")
with zipfile.ZipFile(BytesIO(payload)) as archive:
    (root / counter.LINUX).write_bytes(archive.read("tiktoken/" + counter.LINUX))
    (root / "LICENSE.tiktoken").write_bytes(archive.read("tiktoken-0.14.0.dist-info/licenses/LICENSE"))
counter.verified(root / counter.LINUX, counter.HASHES[counter.LINUX])
(root / "o200k_base.json").write_bytes(counter.verified(profile / "o200k_base.json", counter.CONFIG))
(root / "o200k_base.tiktoken").write_bytes(counter.verified(Path("/tmp/vocabulary"), counter.VOCABULARY))
words = Path("/tmp/words/usr/share/dict/american-english")
data = words.read_bytes() if words.is_file() else gzip.decompress(words.with_suffix(".gz").read_bytes())
data.decode("utf-8")
(profile / "public-words.txt").write_bytes(data)
shutil.copyfile("/tmp/words/usr/share/doc/wamerican/copyright", profile / "LICENSE.wamerican")
(profile / "NOTICE.geonames").write_text(
    "Geographic data from GeoNames (https://www.geonames.org/) via geonamescache 3.0.0. "
    "Licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).\n")
PY
RUN --network=none --mount=type=bind,source=aws/campus/worker_root.py,target=/assemble.py python -IB /assemble.py profile
# The probe only exists in the builder. It runs against the final filesystem.
COPY <<'PY' /verify.py
import os
from pathlib import Path
import pwd, ssl, sqlite3, tempfile, uuid, zoneinfo
import psycopg, psycopg_binary
assert os.getuid() == os.getgid() == 65534 and pwd.getpwuid(65534).pw_name == "nobody"
assert uuid.uuid4().version == 4 and zoneinfo.ZoneInfo("America/Chicago")
assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 20
assert sqlite3.connect(":memory:").execute("select 1").fetchone() == (1,)
assert not any(Path(p).exists() for p in ("/bin/sh", "/usr/bin/perl", "/usr/bin/mount",
                                         "/usr/bin/umount", "/usr/bin/nsenter", "/usr/bin/apt"))
with tempfile.TemporaryFile() as temp:
    temp.write(b"ok")
from hashlib import sha256
import shutil
from tempfile import TemporaryDirectory
from PIL import Image, ImageDraw, ImageFont
from unittest.mock import patch, Mock
from botocore.auth import SigV4Auth
from botocore.credentials import ContainerProvider
import origin_match, personality_worker, prepare_internal_recall, profile_worker
import bedrock_provider, profile_job, profile_storage, profile_store
import sol_student, sol_runtime, sol_evidence, sol_publication
import engine, anchor_reader, anchor_vision, calendar_places, discovery_inputs, vision
from comparative_selection import Revision
from jsonschema import Draft202012Validator
import breadth_plan, direct_claims
assert Revision.BREADTH.value == "breadth-v1"
assert engine.local_counter.count("bird – 雪 <|endoftext|>".encode()) == 11
assert engine.core.SOL == anchor_reader.SOL and engine.core.LUNA == anchor_reader.LUNA
Draft202012Validator.check_schema(direct_claims.schema())
for scoped in (True, False):
    Draft202012Validator.check_schema(breadth_plan.schema(scoped, 3))
geo = sol_evidence._cities()
assert geo.countries and geo.cities
words = sol_evidence._vocabulary()
assert words.base and words.names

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

FROM scratch
COPY --from=runtime-builder /rootfs/ /
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1 \
    HOME=/nonexistent LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin LD_LIBRARY_PATH=/usr/local/lib \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt OPENSSL_CONF=/etc/ssl/openssl.cnf AWS_EC2_METADATA_DISABLED=true
ENV OMP_THREAD_LIMIT=1 TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
ENV PYTHONPATH=/app/aws/campus/profile:/app/aws/campus/inference:/app/tools:/app/semantic/src:/app/aws/private_sol:/app/aws/experiments/nova
RUN --network=none ["python", "-IB", "aws/campus/worker_components.py", "profile"]
USER 65534:65534
RUN --network=none --mount=type=bind,from=runtime-builder,source=/verify.py,target=/verify.py ["/usr/bin/timeout", "--kill-after=110s", "90s", "python", "-B", "/verify.py"]
ENTRYPOINT ["python", "-B", "aws/campus/profile/profile_worker.py"]
