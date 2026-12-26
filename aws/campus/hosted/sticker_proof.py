"""Unpublished synthetic proof only. No model, app, queue or delivery credentials."""
import base64
import hashlib
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit, parse_qs

import staging_art


def proof():
    lane = os.environ.pop("WRITTEN_TEST_LANE")
    if lane not in ("origin", "pet") or os.environ.pop("WRITTEN_TEST_MODE") != "proof":
        raise ValueError("mode")
    staging_art._credentials(lane, False)
    config = json.loads(os.environ.pop("WRITTEN_TEST_OUTPUTS"))
    src, dst = (urlsplit(config[k]) for k in ("read", "proof"))
    if (src.netloc != dst.netloc
            or not re.fullmatch(r"written-sticker-test-[0-9a-f]{32}\.s3\.us-east-1\.amazonaws\.com", src.netloc)
            or src.scheme != "https" or dst.scheme != "https"
            or src.path != f"/{lane}/source.png.b64" or dst.path != f"/{lane}/proof.png.b64"
            or parse_qs(dst.query).get("X-Amz-SignedHeaders") != ["host;if-none-match"]):
        raise ValueError("proof-target")
    conn = HTTPSConnection(src.netloc, timeout=45)
    try:
        conn.request("GET", src.path + "?" + src.query)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("read")
        raw = base64.b64decode(response.read(30_000_000), validate=True)
    finally:
        conn.close()
    if hashlib.sha256(raw).hexdigest() != config["digest"]:
        raise ValueError("unexpected-source")
    if lane == "origin":
        # Only for the specific synthetic print whose lettering was visually
        # transcribed by the operator. This never approves a city edition.
        if config.get("observedLabel") != "ST. LOUIS":
            raise ValueError("invalid-label")
        from origin_art import Editions, Place, finish
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "input.png"
            p.write_bytes(raw)
            png = finish(p, Place("St. Louis", "US"), Editions().reference, reviewed=True)
    else:
        from pet_artist import _finish
        png, _ = _finish(raw)
    staging_art._validate(lane, png)
    conn = HTTPSConnection(dst.netloc, timeout=45)
    try:
        conn.request("PUT", dst.path + "?" + dst.query, base64.b64encode(png), {"If-None-Match": "*"})
        if conn.getresponse().status != 200:
            raise ValueError("write")
    finally:
        conn.close()
    return dict(status="proof", published=False, lane=lane, calls=[], bytes=len(png),
                sha256=hashlib.sha256(png).hexdigest(), source=config["digest"])


if __name__ == "__main__":
    try:
        print(json.dumps(proof()))
    except Exception as exc:
        print(json.dumps(dict(status="failed", step="proof", error=type(exc).__name__)))
        sys.exit(1)
