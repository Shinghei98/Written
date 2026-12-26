"""Render the pilot sticker stack offline. Both modes leave the schedule disabled."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import release_workers
    import shared_pool as pool
    import stacks_phone
    from stacks import REGION, att, ref, resource
finally:
    sys.path.pop(0)


def render(*, account, project, vpc, subnets, image, secrets, armed=False, shared_pool=False):
    if (type(armed) is not bool or not isinstance(subnets, list) or len(subnets) != 2
            or not all(isinstance(v, str) and re.fullmatch("subnet-[a-f0-9]{17}", v) for v in subnets)
            or subnets[0] == subnets[1]):
        raise ValueError("invalid pilot network or mode")
    prefix = f"arn:aws:secretsmanager:{REGION}:{account}:secret:written/pilot/stickers/dispatch"
    if (not isinstance(secrets, dict) or not isinstance(secrets.get("dispatch"), str)
            or not re.fullmatch(re.escape(prefix) + "-[A-Za-z0-9]{6}", secrets["dispatch"])):
        raise ValueError("expected a dedicated pilot sticker dispatch secret ARN")
    workers = release_workers.render(account=account, project=project, vpc=vpc, image=image,
        secrets={k: v for k, v in secrets.items() if k != "dispatch"})
    resources = workers["Resources"]
    outputs = {k: v["Value"] for k, v in workers["Outputs"].items()}
    resources["Cluster"] = resource("ECS::Cluster")
    lanes = {}
    for lane in release_workers.LANES:
        job, pull = lane.title() + "Job", lane.title() + "Pull"
        lanes[lane] = dict(Job=ref(job), Pull=att(pull))
        if not armed:
            del resources[pull]["Properties"]["Policies"]
            container, = resources[job]["Properties"]["ContainerDefinitions"]
            del container["Secrets"]
    resources.update(stacks_phone.dispatcher_resources(
        account, att("Cluster"), outputs["Group"], subnets, project, secrets["dispatch"],
        **lanes, enabled=False, reserved=armed, armed=armed))
    pool.configure(resources, armed=armed, shared_pool=shared_pool)
    outputs.update(Cluster=att("Cluster"), Rule=ref("Heartbeat"), Tick=ref("Tick"),
                   DispatchLogs=ref("Logs"))
    return stacks_phone.template(
        "Written pilot sticker tasks and dispatcher. Schedule disabled.", resources, outputs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--arm", action="store_true",
                        help="Restore scoped runtime grants. Keep the schedule disabled.")
    parser.add_argument("--shared-pool", action="store_true", help="Use a DynamoDB lock with --arm.")
    args = parser.parse_args()
    if args.shared_pool and not args.arm:
        parser.error("--shared-pool requires --arm")
    try:
        document = render(armed=args.arm, shared_pool=args.shared_pool, **json.load(sys.stdin))
    except (TypeError, ValueError):
        raise SystemExit("Invalid sticker metadata. Check the pilot target, network, image and secret ARNs.") from None
    print(json.dumps(document, separators=(",", ":")))
