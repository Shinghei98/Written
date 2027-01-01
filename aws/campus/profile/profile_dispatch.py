"""One bounded batch per tick. Only trusted deployment settings select a pool."""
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
STUDENT_FAMILY = "written-campus-student-profile"
REPLAY_PROJECT = "cijwovvfnudkphjhlvxs"


def limits(active, minutes, pool_id=None):
    if pool_id is not None:
        if (not isinstance(pool_id, str)
                or not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", pool_id)
                or not pool_id.strip("0-") or type(active) is not int or not 1 <= active <= 16
                or type(minutes) is not int or not 45 <= minutes <= 90):
            raise ValueError("invalid-pool")
        return active, minutes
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
    student = env.get("PROFILE_TARGET") == "armed-student-sol"
    if student:
        if (not pilot or env.get("AWS_REGION") != REGION
                or not cluster.endswith(":cluster/" + STUDENT_FAMILY) or not env.get("PROFILE_POOL_ID")):
            raise ValueError("invalid-student-scope")
        limits(int(env["MAX_ACTIVE"]), int(env["MAX_MINUTES"]), env["PROFILE_POOL_ID"])
    elif pilot:
        if (env.get("PROFILE_TARGET") != "armed-pilot" or env.get("AWS_REGION") != REGION
                or not cluster.endswith(":cluster/" + PILOT_FAMILY)):
            raise ValueError("pilot-not-armed")
        limits(int(env["MAX_ACTIVE"]), int(env["MAX_MINUTES"]), env.get("PROFILE_POOL_ID"))
    elif "PROFILE_TARGET" in env or "PROFILE_POOL_ID" in env:
        raise ValueError("wrong-project")
    path = "pilot/profile/dispatch" if pilot else r"staging/profile/dispatch(?:-[0-9a-f]{8})?"
    family = PILOT_FAMILY if pilot else r"[a-zA-Z0-9_-]+"
    if student:
        path, family = "student/profile/dispatch", STUDENT_FAMILY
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


def demand(project, secret, *, heartbeat=False, pool_id=None, active=0, capacity=None):
    # Read AWSCURRENT on each invocation. The secret never enters events, tasks or logs.
    raw = client("secretsmanager").get_secret_value(SecretId=secret, VersionStage="AWSCURRENT")
    cfg = json.loads(raw["SecretString"])
    host = project + ".supabase.co"
    if (set(cfg) != {"url", "key", "token"} or cfg["url"] != "https://" + host
            or not _public_key(cfg["key"], project) or not re.fullmatch(r"[a-f0-9]{64}", cfg["token"])):
        raise ValueError("invalid-secret")
    with closing(HTTPSConnection(host, timeout=6)) as conn:
        route = "/rest/v1/rpc/written_profile_heartbeat" if heartbeat else "/rest/v1/rpc/written_profile_dispatch"
        params = {"p_token": cfg["token"]}
        if pool_id is not None:
            route = "/rest/v1/rpc/written_profile_pool_dispatch"
            if os.environ.get("PROFILE_TARGET") == "armed-student-sol":
                route = "/rest/v1/rpc/student_written_profile_pool_dispatch"
            params.update(p_event=pool_id, p_active=active, p_capacity=capacity)
        conn.request("POST", route,
                     body=json.dumps(params).encode(),
                     headers={"apikey": cfg["key"], "Content-Type": "application/json"})
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError("demand-denied")
        raw = reply.read(65)
        if len(raw) > 64:
            raise ValueError("oversized-demand")
        due = json.loads(raw)
        if pool_id is not None:
            if type(due) is not int or not 0 <= due <= 8:
                raise ValueError("invalid-pool-demand")
        elif type(due) is not bool:
            raise ValueError("invalid-demand")
        return due


def pilot_full(ecs, listing, cluster, task, active, minutes, *, family=PILOT_FAMILY):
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
                or t["startedBy"] != family or t["launchType"] != "FARGATE"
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
    student = os.environ.get("PROFILE_TARGET") == "armed-student-sol"
    started_by = STUDENT_FAMILY if student else PILOT_FAMILY if pilot else STARTED_BY
    # Default desiredStatus includes provisioning. Conserve the single slot
    # on an incomplete listing. The database lease remains authoritative.
    listing = ecs.list_tasks(cluster=cluster, startedBy=started_by)
    if not isinstance(listing["taskArns"], list):
        raise ValueError("invalid-list")
    event_id = os.environ.get("PROFILE_POOL_ID") if pilot or student else None
    if pilot or student:
        limit = int(os.environ["MAX_ACTIVE"])
        full = pilot_full(ecs, listing, cluster, task, limit, int(os.environ["MAX_MINUTES"]),family=started_by)
        if full and event_id is None:
            demand(project, secret, heartbeat=True)
            return "active"
    elif listing["taskArns"] or listing.get("nextToken"):
        return "active"
    if event_id is not None:
        # Even when full, sweep lost leases and refresh the heartbeat. SQL
        # limits launches separately from the claims made by running tasks.
        active = len(listing["taskArns"])
        count = demand(project, secret, pool_id=event_id, active=active, capacity=limit)
        if type(count) is not int or not 0 <= count <= min(8, limit-active):
            raise ValueError("unapproved-batch")
        if not count:
            return "active" if full else "idle"
        token = f"pool-{event_id}-{int(time()) // 60}"
    else:
        if not demand(project, secret):
            return "idle"
        count = 1
        token = f"{started_by}-{int(time()) // 60}"
    result = ecs.run_task(cluster=cluster, taskDefinition=task, launchType="FARGATE", count=count,
                          networkConfiguration=network, enableExecuteCommand=False,
                          startedBy=started_by, clientToken=token)
    launched = result["tasks"]
    if (result.get("failures") or len(launched) != count
            or len({t.get("taskArn") for t in launched}) != count
            or any(not t.get("taskArn") or t.get("clusterArn") != cluster
                   or t.get("taskDefinitionArn") != task for t in launched)):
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
