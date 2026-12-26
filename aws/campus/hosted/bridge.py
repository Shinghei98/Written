"""One synthetic job from a dedicated Supabase schema, with ephemeral local processing."""
from contextlib import redirect_stderr, redirect_stdout
import json
import os
from pathlib import Path
import re
import signal
import sys
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

import campus_profile
import rehearse
from staging_art import _validate


CA = Path(__file__).resolve().parents[2] / "ingestion" / "supabase-ca.pem"
CLAIM = "select owner_id,import_id,records,token from written_campus.claim(%s)"
COMPLETE = "select written_campus.complete(%s,%s,%s,%s,%s,%s,%s,%s)"


def require(condition):
    if not condition:
        raise ValueError("Invalid staging job")


def connection():
    # Never forward the pool password or libpq overrides to the temporary database.
    password = os.environ.pop("WRITTEN_TEST_PASSWORD")
    host = os.environ.pop("WRITTEN_TEST_HOST")
    project = os.environ.pop("WRITTEN_TEST_PROJECT")
    job = UUID(os.environ.pop("WRITTEN_TEST_JOB"))
    require(password and job.int and not any(k.startswith("PG") for k in os.environ))
    require(re.fullmatch(r"aws-[0-9]-us-east-1\.pooler\.supabase\.com", host))
    require(re.fullmatch(r"[a-z]{20}", project))
    return job, psycopg.connect(host=host, user="written_campus_runner." + project, password=password,
                                port=5432, dbname="postgres", connect_timeout=12, prepare_threshold=None,
                                gssencmode="disable", sslmode="verify-full",
                                sslrootcert=str(CA))


class Remote:
    def __init__(self, owner, reply, records, token):
        require(all(isinstance(v, UUID) and v.int for v in (owner, reply, token)))
        self.owner, self.reply, self.token = owner, reply, token
        self.rows = records
        self.report = self.art = None
        self.records(owner, reply)

    def records(self, owner_id, import_id):
        require((UUID(str(owner_id)), UUID(str(import_id))) == (self.owner, self.reply))
        expected = campus_profile.records(self.owner, self.reply)
        require(isinstance(self.rows, list) and (self.rows == expected or self.rows == expected[::-1]))
        return self.rows

    def profile(self, report):
        require(self.report is None and report["summary"]["live"] is False)
        require(report["proof"]["chatgpt_import_id"] == str(self.reply))
        require(re.fullmatch(r"[a-f0-9]{64}", report["digest"]))
        require(len(report["claims"]) == len(report["questions"]) == 1)
        for question in report["questions"]:
            provenance = question["provenance"]
            require(provenance["prediction_sha256"] == report["digest"])
            campus_profile.swipe_receipts.verify(provenance, self.owner, self.reply,
                                                  question["id"], question["question"])
        self.report = report

    def capture(self, review, city_png, pet_png):
        require(self.report and self.art is None and review["ready"] and not review["unavailable"])
        for item, claim in zip(review["items"], self.report["claims"], strict=True):
            require(all(item[k] == claim[k] for k in ("id", "label", "kind", "confidence", "reason")))
            require(item["evidence_count"] == len(claim["evidence"]))
            require(not {"model", "evidence", "revision"}.intersection(item))
        _validate("origin", city_png)
        _validate("pet", pet_png)
        self.art = review["items"], city_png, pet_png

    def projection(self, job):
        items, city, pet = self.art
        return (job, self.token, self.report["digest"], Jsonb(self.report["claims"]),
                Jsonb(self.report["questions"]), Jsonb(items), city, pet)


def timeout(*_):
    os.write(1, b'{"status":"failed","step":"timeout"}\n')
    os._exit(124)


def main(args):
    if args:
        return 2
    os.umask(0o077)
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(240)
    step = "connect"
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            job, connection_handle = connection()
            with connection_handle as db:
                step = "claim"
                row, = db.execute(CLAIM, (job,)).fetchall()
                remote = Remote(*row)
                db.commit()
                step = "pipeline"
                with rehearse.postgres() as dsn:
                    summary = rehearse.pipeline(dsn, False, remote=remote)
                step = "validate"
                require(summary["signedClaimsReadBack"] and summary["completedLeaseRetired"])
                arguments = remote.projection(job)
                step = "publish"
                require(db.execute(COMPLETE, arguments).fetchone()[0] is True)
                db.commit()
                step = "replay"
                require(db.execute(COMPLETE, arguments).fetchone()[0] is False)
        print(json.dumps(dict(status="ok", step="replay", replayRejected=True, jobs=1,
                              claims=len(remote.report["claims"]), questions=len(remote.report["questions"]),
                              reviewItems=len(remote.art[0]), homeCity=1, pet=1)))
        return 0
    except Exception:
        print(json.dumps(dict(status="failed", step=step)))
        return 1
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
