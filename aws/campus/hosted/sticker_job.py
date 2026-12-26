"""Second part of the per-job Fargate command. No user-supplied prompts or file inputs."""
from contextlib import redirect_stdout, redirect_stderr
import hashlib
import json
import os
import re
import signal
import sys
from time import monotonic, sleep
from uuid import UUID

import psycopg
import staging_art

if "run_lane" not in globals():
    from sticker_lane import run_lane


def settings():
    env = os.environ
    lane = env.pop("WRITTEN_TEST_LANE")
    mode = env.pop("WRITTEN_TEST_MODE")
    host = env.pop("WRITTEN_TEST_HOST")
    project = env.pop("WRITTEN_TEST_PROJECT")
    job = UUID(env.pop("WRITTEN_TEST_JOB"))
    password = env.pop("WRITTEN_TEST_PASSWORD")
    if (lane not in ("pet", "origin") or mode not in ("live", "fixture") or job.version != 4
            or host != "aws-0-us-east-1.pooler.supabase.com" or not re.fullmatch("[a-z]{20}", project)
            or not password or any(v.startswith("PG") for v in env)):
        raise ValueError("configuration")
    key = staging_art._credentials(lane, mode == "live")
    if mode == "live":
        env.pop(staging_art._KEYS[lane])
        if not re.fullmatch(r"sk-[\w-]{25,}", key, re.ASCII):
            raise ValueError("key-format")
    return lane, mode, job, key, dict(host=host, port=5432, user="written_sticker_" + lane + "." + project,
        dbname="postgres", password=password, connect_timeout=12, prepare_threshold=None,
        gssencmode="disable", sslmode="verify-full", sslrootcert="/app/aws/ingestion/supabase-ca.pem",
        autocommit=True)


def _connect(config, report, until):
    """Allow one quiet period per task for pooler recovery. Never retry a statement."""
    try:
        return psycopg.connect(**config)
    except psycopg.OperationalError as exc:
        pooled = str(exc).lower()
        if exc.sqlstate in ("28P01", "28000") or "password authentication failed" in pooled:
            report["connectionError"] = "credentials"
            raise
        transient = any(token in pooled for token in
                        ("eauthquery", "auth_query", "circuit breaker", "connection refused",
                         "connection timed out", "timeout expired", "temporarily blocked"))
        report["connectionError"] = "pooler-transient" if transient else "other"
        if not transient or report.get("connectWaitSeconds") or monotonic() + 140 >= until:
            raise
    report["connectWaitSeconds"] = 125
    sleep(125)
    return psycopg.connect(**config)


def _city_controls(source, key, current, report):
    """Review the saved original blind to its title. The negative uses the same pixels."""
    from tempfile import TemporaryDirectory
    from pathlib import Path
    import origin_art_worker as cities
    import origin_art

    digest = "569d11c49ed97d19613fa0018046eb3a21e583f958f94b98c722e66aca646536"
    if not isinstance(source, bytes) or hashlib.sha256(source).hexdigest() != digest:
        raise ValueError("unexpected-control")
    place = origin_art.Place("St. Louis", "US")
    reference = origin_art.Editions().reference
    sample = reference.read_bytes()
    result = report["controls"] = {"sourceSHA256": digest}

    class ReviewOnly(staging_art._Origin):
        stages = ("review", "review")

        def _post(self, path, payload, timeout):
            if path != "/v1/responses" or len(self.calls) >= 2 or not current() or payload.get("tools"):
                raise RuntimeError("control-budget")
            return super()._post(path, payload, timeout)

    judge = ReviewOnly(key)
    result["calls"] = judge.calls
    try:
        judge.verify(place, "Union Station", "A Romanesque stone railway terminal with a tall square clock tower.",
                     source, sample)
    except cities.ReviewRejected as exc:
        result["negativeReasons"] = list(exc.reasons)
        if "landmark-mismatch" not in exc.reasons and "wrong-landmark" not in exc.reasons:
            raise
    else:
        raise RuntimeError("wrong-landmark-accepted")
    result["wrongLandmarkRejected"] = True
    judge.verify(place, "Gateway Arch", "A single tall, smooth, tapering stainless steel arch "
                 "on the riverfront with the city skyline behind it.", source, sample)
    result["originalAccepted"] = True
    with TemporaryDirectory() as d:
        path = Path(d) / "candidate.png"
        path.write_bytes(source)
        proof = origin_art.finish(path, place, reference, reviewed=True)
    staging_art._validate("origin", proof)
    result["finishedSHA256"] = hashlib.sha256(proof).hexdigest()
    if result["finishedSHA256"] != "0df2499855edeb0aabae1921d71c114c42425aa12d2408af53c34cc8f5d45a34":
        raise RuntimeError("different-proof")


def execute(report):
    if os.environ.get("WRITTEN_TEST_MODE") == "s3-live":
        return execute_s3(report)
    lane, mode, job, key, config = settings()
    report.update(lane=lane, mode=mode, step="connect")
    if "artist_sha" in globals():
        report["artistSHA256"] = artist_sha
    controls = os.environ.pop("WRITTEN_TEST_CONTROLS", "")
    if controls and (lane, mode, controls) not in (("origin", "live", "city-v1"),
                                                  ("pet", "live", "pet-recheck-v1")):
        raise ValueError("invalid-controls")
    until = monotonic() + 730
    # Each statement commits on its own. No connection is held while a provider runs.
    def one(sql, *args):
        with _connect(config, report, until) as db:
            return db.execute(sql, args).fetchone()[0]

    take = "select written_campus.sticker_take(%s,%s)"
    publish = "select written_campus.sticker_save(%s,%s,%s)"
    report["step"] = "claim"
    token = one(take, job, mode)
    if not isinstance(token, UUID):
        raise RuntimeError("no-job")
    def current():
        return one("select written_campus.sticker_current(%s,%s)", job, token)

    def preview(raw):
        if mode != "live" or not 67 <= len(raw) <= 20 * 1024 * 1024:
            raise ValueError("invalid-preview")
        report["step"] = "preview"
        if one("select written_campus.sticker_preview(%s,%s,%s)", job, token, raw) is not True:
            raise RuntimeError("lost-ticket")
        report.update(previewBytes=len(raw), previewSHA256=hashlib.sha256(raw).hexdigest(), step="render")

    options = {}
    if controls == "city-v1":
        report["step"] = "controls"
        _city_controls(one("select written_campus.sticker_review_source(%s,%s)", job, token),
                       key, current, report)
    elif controls == "pet-recheck-v1":
        report["step"] = "controls"
        raw = one("select written_campus.sticker_pet_source(%s,%s)", job, token)
        digest = "bdc1a7b1b22bff7022f70ed1d2c4e4d338b3a5c1435c4ddd73fea4a9d1b9d888"
        if not isinstance(raw, bytes) or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("unexpected-control")
        report["reusedPreviewSHA256"] = digest
        options["saved_pet"] = raw
    report["step"] = "render"
    png = run_lane(lane, key, current, report, preview, **options)
    report["step"] = "publish"
    if one(publish, job, token, png) is not True:
        raise RuntimeError("lost-ticket")
    report["step"] = "verify"
    if one(publish, job, token, png) is not False or current() is not False or one(take, job, mode) is not None:
        raise RuntimeError("replay")
    report.update(status="ok", replayRejected=True, bytes=len(png),
                  sha256=hashlib.sha256(png).hexdigest(), size=staging_art._SIZES[lane])


def deadline(*_):
    os.write(1, b'{"status":"failed","step":"timeout"}\n')
    os._exit(124)


def main():
    os.umask(0o077)
    report = {"status":"failed", "step":"settings"}
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(740)
    start = monotonic()
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            execute(report)
        return 0
    except Exception as exc:
        # Don't echo any provider or database description, request data or account identifiers.
        report.update(error=type(exc).__name__, sqlstate=getattr(exc, "sqlstate", None))
        if isinstance(exc, getattr(staging_art.origin_art, "ArtError", ())):
            import origin_art_worker
            allowed = getattr(origin_art_worker, "REVIEW_REASONS", ())
            report["reviewReasons"] = [k for k in getattr(exc, "reasons", ()) if k in allowed]
        codes = ("pet-result", "city-result", "pet-job", "city-job", "print-review-failed",
                 "invalid-print", "palette-mismatch", "label-missing", "border-in-print",
                 "transparent-print", "invalid-cutout", "rejected-sticker", "incomplete-review",
                 "reader-incomplete", "landmark-unverified", "illustration-service-error",
                 "provider-error", "missing-synthetic-pet", "unexpected-call",
                 "different-proof", "wrong-landmark-accepted", "unexpected-control")
        if len(exc.args) == 1 and type(exc.args[0]) is str and exc.args[0] in codes:
            report["reason"] = exc.args[0]
        return 1
    finally:
        signal.alarm(0)
        report["elapsedMs"] = round((monotonic() - start) * 1000)
        print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    sys.exit(main())
