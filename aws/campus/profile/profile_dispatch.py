"""One launch at most per minute. No event fields select work or a target."""
from base64 import urlsafe_b64decode
from contextlib import closing
from datetime import datetime
from http.client import HTTPSConnection
import json
import os
import re
from time import time


REGION = "us-east-1"
STARTED_BY = "written-profile"
PILOT_PROJECT = "fwnezkbesjoazlpaflbq"
PILOT_FAMILY = "written-campus-pilot-profile"


def limits(active, minutes):
    if type(active) is not int or type(minutes) is not int or not 1 <= active <= 4 or not 15 <= minutes <= 90:
        raise ValueError("invalid-limits")
    return active, minutes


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
    pilot = project == PILOT_PROJECT
    if pilot:
        if (env.get("PROFILE_TARGET") != "armed-pilot" or env.get("AWS_REGION") != REGION
                or not cluster.endswith(":cluster/" + PILOT_FAMILY)):
            raise ValueError("pilot-not-armed")
        limits(int(env["MAX_ACTIVE"]), int(env["MAX_MINUTES"]))
    elif "PROFILE_TARGET" in env:
        raise ValueError("wrong-project")
    path = "pilot/profile/dispatch" if pilot else r"staging/profile/dispatch(?:-[0-9a-f]{8})?"
    family = PILOT_FAMILY if pilot else r"[a-zA-Z0-9_-]+"
    if (not target or not re.fullmatch("[a-z0-9]{20}", project)
            or not re.fullmatch(f"arn:aws:secretsmanager:{REGION}:{target[1]}:secret:written/"
                                + path + r"-[a-zA-Z0-9]{6}", secret)
            or not re.fullmatch(f"arn:aws:ecs:{REGION}:{target[1]}:task-definition/"
                                + family + r":[1-9][0-9]*", task)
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


def demand(project, secret, *, heartbeat=False):
    # Read AWSCURRENT on each invocation. The secret never enters events, tasks or logs.
    raw = client("secretsmanager").get_secret_value(SecretId=secret, VersionStage="AWSCURRENT")
    cfg = json.loads(raw["SecretString"])
    host = project + ".supabase.co"
    if (set(cfg) != {"url", "key", "token"} or cfg["url"] != "https://" + host
            or not _public_key(cfg["key"], project) or not re.fullmatch(r"[a-f0-9]{64}", cfg["token"])):
        raise ValueError("invalid-secret")
    with closing(HTTPSConnection(host, timeout=6)) as conn:
        route = "/rest/v1/rpc/written_profile_heartbeat" if heartbeat else "/rest/v1/rpc/written_profile_dispatch"
        conn.request("POST", route,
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


def pilot_full(ecs, listing, cluster, task, active, minutes):
    """Refuse incomplete inventory. Stop at most one verified stale task, then alarm."""
    arns = listing["taskArns"]
    prefix = cluster.replace(":cluster/", ":task/") + "/"
    if (listing.get("nextToken") or len(arns) > 100 or len(set(arns)) != len(arns)
            or any(not re.fullmatch(re.escape(prefix) + "[0-9a-f]{32}", arn) for arn in arns)):
        raise ValueError("partial-list")
    if not arns:
        return False
    details = ecs.describe_tasks(cluster=cluster, tasks=arns)
    tasks = details["tasks"]
    if (details.get("failures") or len(tasks) != len(arns)
            or {t["taskArn"] for t in tasks} != set(arns)):
        raise ValueError("incomplete-inventory")
    for t in tasks:
        created = t["createdAt"]
        if (t["clusterArn"] != cluster or t["taskDefinitionArn"] != task
                or t["startedBy"] != PILOT_FAMILY or t["launchType"] != "FARGATE"
                or not isinstance(created, datetime) or created.tzinfo is None):
            raise ValueError("unexpected-worker")
    oldest = min(tasks, key=lambda t: t["createdAt"])
    # Account for image pull and the in-container timeout's TERM grace period.
    if time() - oldest["createdAt"].timestamp() >= minutes * 60 + 300:
        ecs.stop_task(cluster=cluster, task=oldest["taskArn"], reason="Written profile lifetime exceeded")
        # A fixed Lambda error triggers the alarm. Never reuse this slot in
        # the same tick or replay an uncertain submission from the scheduler.
        raise RuntimeError("worker-timeout")
    if len(arns) > active:
        raise ValueError("unexpected-concurrency")
    return len(arns) == active


def dispatch(project, secret, cluster, task, network):
    ecs = client("ecs")
    pilot = project == PILOT_PROJECT
    started_by = PILOT_FAMILY if pilot else STARTED_BY
    # Default desiredStatus includes provisioning. Conserve the single slot
    # on an incomplete listing. The database lease remains authoritative.
    listing = ecs.list_tasks(cluster=cluster, startedBy=started_by)
    if not isinstance(listing["taskArns"], list):
        raise ValueError("invalid-list")
    if pilot:
        if pilot_full(ecs, listing, cluster, task, int(os.environ["MAX_ACTIVE"]), int(os.environ["MAX_MINUTES"])):
            # Keep admission liveness fresh without spending a launch. A
            # heartbeat response can never authorize another task.
            demand(project, secret, heartbeat=True)
            return "active"
    elif listing["taskArns"] or listing.get("nextToken"):
        return "active"
    # The RPC debits a bounded signal. A busy slot must not spend one.
    if not demand(project, secret):
        return "idle"
    result = ecs.run_task(cluster=cluster, taskDefinition=task, launchType="FARGATE", count=1,
                          networkConfiguration=network, enableExecuteCommand=False,
                          startedBy=started_by, clientToken=f"{started_by}-{int(time()) // 60}")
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
