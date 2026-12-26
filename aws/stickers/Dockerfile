# Build from the repository root with docker build -f aws/stickers/Dockerfile .
# Provide origin or pet, optionally followed by --once or --drain LIMIT.
FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 HOME=/nonexistent

COPY aws/stickers/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt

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

# The illustrator independently transcribes the label. No English-only OCR
# is installed by default. An installed engine can reject a mismatched label.
USER nobody:nogroup
RUN PYTHONPATH=tools python -B - <<'PY'
from hashlib import sha256
from pathlib import Path
import finish_origin_art, origin_art_worker, pet_artist, pet_reference, psycopg, sticker_worker
from origin_art import Editions, Place
ca = Path("aws/ingestion/supabase-ca.pem").read_bytes()
if sha256(ca).hexdigest() != "700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7":
    raise ValueError("Unexpected Supabase CA")
editions = Editions()
for row in editions.rows:
    editions.lookup(Place(row["city"], row["country"]))
PY
RUN python -B tools/staging_art.py pet && python -B tools/staging_art.py origin
ENTRYPOINT ["python", "-B", "tools/sticker_worker.py"]
