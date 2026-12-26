"""Run an existing Written staging stack once. Requires boto3 in the operator's environment."""
import argparse
import json
import re
import time

import stage
import stacks


# Applied us-east-1 Mantle limits are separate from the Bedrock Runtime limits.
MANTLE_TPM = {
    "openai.gpt-6-luna": {"input": "L-2BB94F7C", "output": "L-C587712D"},
    "openai.gpt-6.2-sol": {"input": "L-90349BF7", "output": "L-E07C0CD5"},
}


def outputs(client, name):
    row, = client.describe_stacks(StackName=stacks.PREFIX + "-" + name)["Stacks"]
    if stacks.TAG not in row.get("Tags", []) or row["StackStatus"] not in ("CREATE_COMPLETE", "UPDATE_COMPLETE"):
        raise ValueError("Stack missing its staging tag or not ready: " + name)
    return {entry["OutputKey"]: entry["OutputValue"] for entry in row["Outputs"]}


def require_models(client):
    """Authorization alone can be true while both marketplace agreements are unavailable."""
    for model in MANTLE_TPM:
        access = client.get_foundation_model_availability(modelId=model)
        if (access.get("modelId") != model or access.get("authorizationStatus") != "AUTHORIZED"
                or access.get("entitlementAvailability") != "AVAILABLE"
                or access.get("regionAvailability") != "AVAILABLE"
                or (access.get("agreementAvailability") or {}).get("status") != "AVAILABLE"):
            raise RuntimeError("Check Bedrock model access and agreement for " + model)


def require_mantle_quotas(client):
    """An active agreement does not imply a usable input or output allowance."""
    blocked = []
    for model, limits in MANTLE_TPM.items():
        for direction, code in limits.items():
            quota = client.get_service_quota(ServiceCode="bedrock", QuotaCode=code)["Quota"]
            value = quota.get("Value")
            if quota.get("QuotaCode") != code or type(value) not in (int, float) or not value > 0:
                blocked.append(f"{model} {direction} ({code})")
    if blocked:
        raise RuntimeError("Check applied Bedrock Mantle token limits for " + ", ".join(blocked))


def run(session, account, batch, live=(), *, integration=None, bedrock=False):
    if (bedrock and not integration) or (integration and live):
        raise ValueError("Choose one integrated or independent test")
    if session.client("sts").get_caller_identity()["Account"] != account:
        raise ValueError("Wrong AWS account")
    if bedrock or "inference" in live:
        require_models(session.client("bedrock"))
        require_mantle_quotas(session.client("service-quotas"))
    cf = session.client("cloudformation")
    base = outputs(cf, "base")
    ecs = session.client("ecs")
    if integration:
        import integrated
        mode = "bedrock" if bedrock else "offline"
        jobs = outputs(cf, "integration-" + mode)
        actual = ecs.describe_task_definition(taskDefinition=jobs["Job"])["taskDefinition"]
        request = integrated.request(account, base, jobs, actual, integration, mode, batch)
        requests = {"integration": request}
    else:
        mode = "live" if live else "offline"
        jobs = outputs(cf, mode)
        requests = {lane: stage.run_request(account, base, jobs, lane, mode, batch)
                    for lane in live or stacks.LANES}
    pending = {}
    for lane, request in requests.items():
        response = ecs.run_task(**request)
        if response.get("failures") or len(response.get("tasks", [])) != 1:
            raise RuntimeError("ECS did not start " + lane)
        arn = response["tasks"][0]["taskArn"]
        pending[arn] = lane
        print(lane, arn, flush=True)
    deadline = time.monotonic() + 960
    while time.monotonic() < deadline:
        time.sleep(10)
        response = ecs.describe_tasks(cluster=base["Cluster"], tasks=list(pending))
        results = stage.task_result(response, pending)
        if results.keys() == requests.keys():
            return results
    raise TimeoutError("Check ECS and CloudWatch before rerunning. Some tasks may still be active.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--batch", required=True, help="16 lowercase hex digits shared by retries of this request")
    parser.add_argument("--live", nargs="+", choices=stacks.LANES, help="paid synthetic checks only")
    parser.add_argument("--integration", metavar="SHA256_DIGEST",
                        help="run the fixed database integration flow using this verified ECR digest")
    parser.add_argument("--bedrock", action="store_true", help="enable two paid calls for the integrated flow")
    args = parser.parse_args()
    if (args.bedrock and not args.integration) or (args.integration and args.live):
        parser.error("Choose --integration [--bedrock] or independent --live checks")
    if not re.fullmatch("[0-9]{12}", args.account) or not re.fullmatch("[0-9a-f]{16}", args.batch):
        parser.error("Expected account ID and batch ID")
    import boto3
    results = run(boto3.Session(region_name=stacks.REGION), args.account, args.batch, args.live,
                  integration=args.integration, bedrock=args.bedrock)
    print(json.dumps(results))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
