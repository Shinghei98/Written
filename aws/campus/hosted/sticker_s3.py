"""Private one-shot delivery for a synthetic AWS test when replay is unavailable.

Bundled between sticker_lane and sticker_job by sticker_tasks.command(s3=True).
The three short-lived URLs are injected by ECS, never included in the command.
"""


def _write_target(url, lane, name):
    import re
    from urllib.parse import urlsplit, parse_qs
    target = urlsplit(url)
    query = parse_qs(target.query)
    if (target.scheme != "https" or target.fragment
            or not re.fullmatch(r"written-sticker-test-[0-9a-f]{32}\.s3\.us-east-1\.amazonaws\.com", target.netloc)
            or target.path != "/" + lane + "/" + name
            or query.get("X-Amz-SignedHeaders") != ["host;if-none-match"]
            or query.get("X-Amz-Expires") != ["900"]):
        raise ValueError("invalid-destination")
    return target.netloc, target.path + "?" + target.query


def execute_s3(report):
    import base64
    import hashlib
    import json
    import os
    from http.client import HTTPSConnection
    from time import monotonic
    from uuid import UUID
    import staging_art

    lane = os.environ.pop("WRITTEN_TEST_LANE")
    job = UUID(os.environ.pop("WRITTEN_TEST_JOB"))
    if (lane not in ("pet", "origin") or job.version != 4 or "WRITTEN_TEST_PASSWORD" in os.environ
            or os.environ.pop("WRITTEN_TEST_MODE") != "s3-live"):
        raise ValueError("invalid-s3-job")
    key = staging_art._credentials(lane, True)
    os.environ.pop(staging_art._KEYS[lane])
    links = json.loads(os.environ.pop("WRITTEN_TEST_OUTPUTS"))
    claim = "claim-text" if lane == "pet" else "claim"
    names = (claim, "source.png.b64", "sticker.png.b64")
    targets = {name: _write_target(links[name], lane, name) for name in names}
    if len({v[0] for v in targets.values()}) != 1:
        raise ValueError("different-buckets")

    def put(name, raw):
        host, path = targets[name]
        conn = HTTPSConnection(host, timeout=45)
        try:
            conn.request("PUT", path, raw, {"If-None-Match": "*"})
            code = conn.getresponse().status
            if code != 200:
                report["storageStatus"] = code
                raise RuntimeError("storage-write")
        finally:
            conn.close()

    report.update(lane=lane, mode="live", delivery="s3", step="claim")
    # A conditional write arbitrates duplicate launches before any provider charge.
    put(claim, str(job).encode("ascii"))
    start = monotonic()

    def preview(raw):
        if not 67 <= len(raw) <= 20 * 1024 * 1024 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("invalid-preview")
        report["step"] = "preview"
        put("source.png.b64", base64.b64encode(raw))
        report.update(previewBytes=len(raw), previewSHA256=hashlib.sha256(raw).hexdigest(), step="render")

    report["step"] = "render"
    png = run_lane(lane, key, lambda: monotonic() - start < 740, report, preview)
    report["step"] = "publish"
    put("sticker.png.b64", base64.b64encode(png))
    report.update(status="ok", bytes=len(png), sha256=hashlib.sha256(png).hexdigest(),
                  size=staging_art._SIZES[lane])
