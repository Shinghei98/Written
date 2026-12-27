# Build from the repository root with docker build -f aws/stickers/Dockerfile .
# Provide origin or pet, optionally followed by --once or --drain LIMIT.
# Share the profile worker's pinned Python 3.12.16 amd64 manifest.
FROM python:3.12-slim-trixie@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd AS runtime-builder
WORKDIR /app
ENV PYTHONUNBUFFERED=1 HOME=/nonexistent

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
rm -rf /var/lib/apt/lists/* /tmp/worker.list
SH

COPY aws/stickers/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps -r requirements.txt \
    && python -m pip check

# Explicit sslrootcert for verified Supabase pooler connections.
COPY aws/ingestion/supabase-ca.pem aws/ingestion/supabase-ca.pem

# Preserve the relative paths read by origin_art.Editions. Keep both the
# COPY list and Dockerfile.dockerignore exact when adding bundled prints.
COPY Written/Resources/origin-art.json Written/Resources/origin-art.json
COPY Written/Assets.xcassets/GardenStampHongKong.imageset/stamp.png Written/Assets.xcassets/GardenStampHongKong.imageset/stamp.png
COPY Written/Assets.xcassets/GardenStampTokyo.imageset/stamp.png Written/Assets.xcassets/GardenStampTokyo.imageset/stamp.png
COPY Written/Assets.xcassets/GardenStampTexas.imageset/stamp.png Written/Assets.xcassets/GardenStampTexas.imageset/stamp.png
COPY Written/Assets.xcassets/GardenStamp_CN_changzhou.imageset/stamp.png Written/Assets.xcassets/GardenStamp_CN_changzhou.imageset/stamp.png
COPY tools/origin_art_worker.py tools/origin_art.py tools/finish_origin_art.py \
     tools/origin_print.txt tools/pet_reference.py tools/pet_artist.py tools/sticker_worker.py tools/staging_art.py tools/
COPY aws/campus/worker_components.py aws/campus/worker_components.py
RUN --network=none --mount=type=bind,source=aws/campus/worker_root.py,target=/assemble.py python -IB /assemble.py stickers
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
import finish_origin_art, origin_art_worker, pet_artist, pet_reference, psycopg, sticker_worker
from origin_art import Editions, Place
ca = Path("aws/ingestion/supabase-ca.pem").read_bytes()
if sha256(ca).hexdigest() != "700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7":
    raise ValueError("Unexpected Supabase CA")
editions = Editions()
for row in editions.rows:
    editions.lookup(Place(row["city"], row["country"]))
PY

FROM scratch
COPY --from=runtime-builder /rootfs/ /
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1 \
    HOME=/nonexistent LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin LD_LIBRARY_PATH=/usr/local/lib \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt OPENSSL_CONF=/etc/ssl/openssl.cnf AWS_EC2_METADATA_DISABLED=true
ENV PYTHONPATH=/app/tools
RUN --network=none ["python", "-IB", "aws/campus/worker_components.py", "stickers"]
USER 65534:65534
RUN --network=none --mount=type=bind,from=runtime-builder,source=/verify.py,target=/verify.py ["python", "-B", "/verify.py"]
RUN --network=none ["python", "-B", "tools/staging_art.py", "pet"]
RUN --network=none ["python", "-B", "tools/staging_art.py", "origin"]
ENTRYPOINT ["python", "-B", "tools/sticker_worker.py"]
