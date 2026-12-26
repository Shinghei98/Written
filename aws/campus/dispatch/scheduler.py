"""One scheduled tick. Deploy as index.handler with reserved concurrency one."""
from contextlib import closing
from http.client import HTTPSConnection
import json
import os
import re
from time import time


LANES = ("pet", "origin")


def client(service):
    import boto3
    from botocore.config import Config
    return boto3.client(service, config=Config(connect_timeout=3, read_timeout=5,
                                               retries={"total_max_attempts": 1}))


def settings():
    env = os.environ
    project, cluster, group = env["PROJECT"], env["CLUSTER"], env["GROUP"]
    secret = env["DISPATCH_SECRET"]
    subnets = env["SUBNETS"].split(",")
    definitions = {lane: env[lane.upper() + "_TASK"] for lane in LANES}
    target = re.fullmatch(r"arn:aws:ecs:([a-z0-9-]+:[0-9]{12}):cluster/[a-zA-Z0-9_-]+", cluster)
    if (not target or not re.fullmatch("[a-z0-9]{20}", project)
            or not secret.startswith("arn:aws:secretsmanager:" + target[1] + ":secret:")
            or not re.fullmatch(r"sg-[a-f0-9]{8}(?:[a-f0-9]{9})?", group)
            or not 1 <= len(subnets) <= 16 or len(set(subnets)) != len(subnets)
            or not all(re.fullmatch(r"subnet-[a-f0-9]{8}(?:[a-f0-9]{9})?", s) for s in subnets)
            or len(set(definitions.values())) != len(LANES)
            or not all(re.fullmatch("arn:aws:ecs:" + target[1] + r":task-definition/[a-zA-Z0-9_-]+:[1-9][0-9]*", d)
                       for d in definitions.values())):
        raise ValueError("configuration")
    network = {"awsvpcConfiguration": dict(securityGroups=[group], subnets=subnets, assignPublicIp="ENABLED")}
    return project, secret, cluster, network, definitions


def demand(project, secret):
    # Read AWSCURRENT on every tick. Never put the token in a URL, event or task.
    value = client("secretsmanager").get_secret_value(SecretId=secret, VersionStage="AWSCURRENT")
    cfg = json.loads(value["SecretString"])
    host = project + ".supabase.co"
    if (set(cfg) != {"url", "key", "token"} or cfg["url"] != "https://" + host
            or not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", cfg["key"])
            or not re.fullmatch(r"[a-f0-9]{64}", cfg["token"])):
        raise ValueError("dispatch-secret")
    with closing(HTTPSConnection(host, timeout=6)) as conn:
        conn.request("POST", "/rest/v1/rpc/written_sticker_dispatch",
                     body=json.dumps({"p_token": cfg["token"]}).encode(),
                     headers={"apikey": cfg["key"], "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("dispatch-denied")
        data = response.read(513)
        if len(data) > 512:
            raise ValueError("unexpected-response")
        due = json.loads(data)
    if not isinstance(due, dict) or set(due) != set(LANES) or any(type(v) is not bool for v in due.values()):
        raise ValueError("unexpected-demand")
    return due


def dispatch(ecs, cluster, network, lane, definition, minute):
    started_by = "written-stickers-" + lane
    # startedBy must be the only filtering parameter. The default desired
    # status RUNNING includes tasks that ECS is still provisioning.
    active = ecs.list_tasks(cluster=cluster, startedBy=started_by)
    if not isinstance(active["taskArns"], list):
        raise ValueError("invalid-task-list")
    if active["taskArns"] or active.get("nextToken"):
        return "active"
    result = ecs.run_task(cluster=cluster, taskDefinition=definition, launchType="FARGATE",
                          count=1, networkConfiguration=network, enableExecuteCommand=False,
                          startedBy=started_by, clientToken=f"{started_by}-{minute}")
    task, = result["tasks"]
    if (result.get("failures") or not task.get("taskArn") or task.get("clusterArn") != cluster
            or task.get("taskDefinitionArn") != definition):
        raise RuntimeError("unexpected-task")
    return "started"


def handler(event, context):
    # Scheduled and manual invocations have identical targets and budgets.
    # Never trust event fields or include SDK diagnostics in Lambda errors.
    try:
        project, secret, cluster, network, definitions = settings()
        due = demand(project, secret)
        summary = {lane: "idle" for lane in LANES}
        if not any(due.values()):
            return summary
        ecs = client("ecs")
        minute = int(time()) // 60
    except Exception:
        raise RuntimeError("sticker-dispatch-check") from None
    for lane in LANES:
        if due[lane]:
            try:
                summary[lane] = dispatch(ecs, cluster, network, lane, definitions[lane], minute)
            except Exception:
                summary[lane] = "failed"
    if "failed" in summary.values():
        raise RuntimeError("sticker-dispatch-" + "-".join(k for k in LANES if summary[k] == "failed"))
    return summary
