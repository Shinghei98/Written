"""Single Lambda tick for the staging profile worker. No event fields are trusted."""
from base64 import urlsafe_b64decode
from contextlib import closing
from http.client import HTTPSConnection
import json
import os
import re
from time import time


REGION = "us-east-1"
STARTED_BY = "written-profile"


def client(service):
    import boto3
    from botocore.config import Config
    return boto3.client(service, region_name=REGION, config=Config(
        connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1},
        ignore_configured_endpoint_urls=True))


def settings(env):
    project, secret = env["PROJECT"], env["DISPATCH_SECRET"]
    cluster, task = env["CLUSTER"], env["PROFILE_TASK"]
    group, subnets = env["GROUP"], env["SUBNETS"].split(",")
    target = re.fullmatch(r"arn:aws:ecs:us-east-1:([0-9]{12}):cluster/[a-zA-Z0-9_-]+", cluster)
    if (not target or not re.fullmatch("[a-z0-9]{20}", project)
            or not re.fullmatch(f"arn:aws:secretsmanager:{REGION}:{target[1]}:secret:written/staging/"
                                r"profile/dispatch(?:-[0-9a-f]{8})?-[a-zA-Z0-9]{6}", secret)
            or not re.fullmatch(f"arn:aws:ecs:{REGION}:{target[1]}:task-definition/"
                                r"[a-zA-Z0-9_-]+:[1-9][0-9]*", task)
            or not re.fullmatch(r"sg-[0-9a-f]{8}(?:[0-9a-f]{9})?", group)
            or len(subnets) != 2 or len(set(subnets)) != 2
            or not all(re.fullmatch(r"subnet-[0-9a-f]{8}(?:[0-9a-f]{9})?", s) for s in subnets)):
        raise ValueError("invalid-target")
    network = {"awsvpcConfiguration": dict(securityGroups=[group], subnets=subnets, assignPublicIp="ENABLED")}
    return project, secret, cluster, task, network


def _public_key(key, project):
    if re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key):
        return True
    # Compatibility check only. The gateway authenticates a legacy project key.
    jwt = re.fullmatch(r"[A-Za-z0-9_-]+\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]+", key)
    if not jwt:
        return False
    claims = json.loads(urlsafe_b64decode(jwt[1] + "==="))
    return claims.get("role") == "anon" and claims.get("ref") == project and "sub" not in claims


def demand(project, secret):
    # Read AWSCURRENT on each invocation. The secret never enters events, tasks or logs.
    raw = client("secretsmanager").get_secret_value(SecretId=secret, VersionStage="AWSCURRENT")
    cfg = json.loads(raw["SecretString"])
    host = project + ".supabase.co"
    if (set(cfg) != {"url", "key", "token"} or cfg["url"] != "https://" + host
            or not _public_key(cfg["key"], project) or not re.fullmatch(r"[a-f0-9]{64}", cfg["token"])):
        raise ValueError("invalid-secret")
    with closing(HTTPSConnection(host, timeout=6)) as conn:
        conn.request("POST", "/rest/v1/rpc/written_profile_dispatch",
                     body=json.dumps({"p_token": cfg["token"]}).encode(),
                     headers={"apikey": cfg["key"], "Content-Type": "application/json"})
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError("demand-denied")
        raw = reply.read(65)
        if len(raw) > 64:
            raise ValueError("oversized-demand")
        due = json.loads(raw)
        if type(due) is not bool:
            raise ValueError("invalid-demand")
        return due


def dispatch(project, secret, cluster, task, network):
    ecs = client("ecs")
    # Default desiredStatus includes provisioning. Conserve the single slot
    # on an incomplete listing. The database lease remains authoritative.
    listing = ecs.list_tasks(cluster=cluster, startedBy=STARTED_BY)
    if not isinstance(listing["taskArns"], list):
        raise ValueError("invalid-list")
    if listing["taskArns"] or listing.get("nextToken"):
        return "active"
    # The RPC debits a bounded signal. A busy slot must not spend one.
    if not demand(project, secret):
        return "idle"
    result = ecs.run_task(cluster=cluster, taskDefinition=task, launchType="FARGATE", count=1,
                          networkConfiguration=network, enableExecuteCommand=False,
                          startedBy=STARTED_BY, clientToken=f"{STARTED_BY}-{int(time()) // 60}")
    launched, = result["tasks"]
    if (result.get("failures") or not launched.get("taskArn") or launched.get("clusterArn") != cluster
            or launched.get("taskDefinitionArn") != task):
        raise ValueError("invalid-task")
    return "started"


def handler(event, context):
    try:
        project, secret, cluster, task, network = settings(os.environ)
        outcome = dispatch(project, secret, cluster, task, network)
    except Exception:
        raise RuntimeError("profile-dispatch-failed") from None
    print(outcome)
    return outcome
