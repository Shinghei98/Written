"""Pair only the three disabled pilot roles, outside migration history.

Run on the trusted operator host with boto3 and psycopg[binary], AWS credentials
and WRITTEN_PILOT_ADMIN_DSN injected privately. Never pass a DSN on the CLI.
    python3.12 -B aws/campus/profile/pair_workers.py --account 123456789012

Uses the existing AWSCURRENT versions. No AWS writes, worker login or test job.
"""
from hashlib import sha256
import logging
import os
from pathlib import Path
import re
import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
try:
    from stage import SUPABASE_CA, SUPABASE_CA_SHA256
finally:
    sys.path.pop(0)

CA = HERE.parents[2] / SUPABASE_CA
PROJECT = "fwnezkbesjoazlpaflbq"
POOLER = "aws-0-us-east-1.pooler.supabase.com"
SECRETS = {
    "written_profile_job": "written/pilot/profile/password",
    "written_pet": "written/pilot/stickers/pet/database",
    "written_origin": "written/pilot/stickers/origin/database",
}
CHECKS = {"logins_disabled_and_limited", "private_worker_grants_exact", "worker_tables_denied",
          "rpc_grants_exact", "controls_rls_enabled", "profile_closed", "artwork_idle",
          "art_gate_installed", "digital_notebook_installed", "catalogue_ready"}


def admin_target(dsn):
    cfg = conninfo_to_dict(dsn)
    if (set(cfg) - {"user", "password", "host", "port", "dbname", "sslmode", "sslrootcert", "gssencmode"}
            or cfg.get("dbname") != "postgres" or not cfg.get("password")
            or (cfg.get("host"), cfg.get("port", "5432"), cfg.get("user")) not in {
                (POOLER, "5432", "postgres." + PROJECT), (POOLER, "6543", "postgres." + PROJECT),
                ("db." + PROJECT + ".supabase.co", "5432", "postgres")}
            or CA.resolve() != CA or sha256(CA.read_bytes()).hexdigest() != SUPABASE_CA_SHA256):
        raise ValueError("pilot-target")
    return dict(cfg, port=cfg.get("port", "5432"), sslmode="verify-full", sslrootcert=str(CA),
                gssencmode="disable", connect_timeout=10, prepare_threshold=None, row_factory=dict_row)


def worker_passwords(account):
    import boto3  # operator dependency only
    if not re.fullmatch(r"[0-9]{12}", account):
        raise ValueError("account")
    client = boto3.client("secretsmanager", region_name="us-east-1",
                          endpoint_url="https://secretsmanager.us-east-1.amazonaws.com", verify=True)
    passwords = {}
    for role, name in SECRETS.items():
        arn = f"arn:aws:secretsmanager:us-east-1:{account}:secret:{name}"
        response = client.get_secret_value(SecretId=arn, VersionStage="AWSCURRENT")
        if (response["Name"] != name or "AWSCURRENT" not in response["VersionStages"]
                or not re.fullmatch(re.escape(arn) + "-[a-zA-Z0-9]{6}", response["ARN"])):
            raise ValueError("unexpected-secret")
        password = response["SecretString"]
        if role != "written_profile_job":
            cfg = conninfo_to_dict(password)
            password = cfg.pop("password")
            if cfg.pop("gssencmode", "disable") != "disable" or cfg != dict(
                    host=POOLER, port="6543", user=role + "." + PROJECT, dbname="postgres",
                    sslmode="verify-full", sslrootcert="/app/" + SUPABASE_CA):
                raise ValueError("artwork-target")
        if not password or "\x00" in password or password in passwords.values():
            raise ValueError("invalid-password")
        passwords[role] = password
    return passwords


def pair(account, dsn):
    if any(k.startswith("PG") for k in os.environ):
        raise ValueError("unexpected-libpq-environment")
    target = admin_target(dsn)
    passwords = worker_passwords(account)
    if target["password"] in passwords.values():
        raise ValueError("overlapping-credentials")
    checks = (HERE / "closed_readiness.sql").read_text()

    def require_closed(db):
        state = db.execute(checks).fetchone()
        if not state or state.keys() != CHECKS or not all(v is True for v in state.values()):
            raise RuntimeError("not-closed")

    # No network calls to Secrets Manager while holding database locks.
    with psycopg.connect(**target) as db:
        db.execute("set local lock_timeout='3s'")
        db.execute("set local statement_timeout='15s'")
        db.execute("""lock table private.campus_profile_routes, private.campus_profile_runs,
            private.campus_profile_consent, private.campus_profile_dispatch, private.campus_profile_budget,
            private.sticker_dispatch_config, private.pet_art_service, private.pet_art, private.origin_art
            in share mode""")
        require_closed(db)
        for role, password in passwords.items():
            # Use libpq locally. PostgreSQL receives only a SCRAM verifier.
            verifier = db.pgconn.encrypt_password(password.encode(), role.encode(),
                                                  b"scram-sha-256").decode("ascii")
            if not verifier.startswith("SCRAM-SHA-256$"):
                raise ValueError("unexpected-verifier")
            db.execute(sql.SQL("alter role {} nologin password {}").format(
                sql.Identifier(role), sql.Literal(verifier)))
        require_closed(db)


def main():
    logging.disable(logging.CRITICAL)
    if len(sys.argv) != 3 or sys.argv[1] != "--account":
        return "Usage: pair_workers.py --account <AWS account ID>"
    try:
        pair(sys.argv[2], os.environ.pop("WRITTEN_PILOT_ADMIN_DSN"))
    except (Exception, KeyboardInterrupt):
        # Neither database diagnostics nor provider exceptions are safe to echo.
        return "Pairing unconfirmed. Check the pilot target, dependencies, credentials and closed readiness."
    print("Three pilot credentials paired. All worker logins remain disabled.")


if __name__ == "__main__":
    sys.exit(main())
