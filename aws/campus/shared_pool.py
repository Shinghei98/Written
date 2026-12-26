"""Optional serialization for an armed dispatcher on unreserved Lambda capacity."""
from stacks import allow, att, ref, resource


# Appended to either inline dispatcher. They share client(), os, time() and handler().
# The sole item survives a crash. Each subsequent caller must wait out the original
# invocation's full remaining lifetime, including an extra five seconds for clock skew.
WRAPPER = '''
def serialized(event, context):
    try:
        from botocore.exceptions import ClientError
        from math import ceil, floor
        remaining = context.get_remaining_time_in_millis()
        if type(remaining) is not int or remaining <= 0:
            raise ValueError("bad-deadline")
        now = time()
        deadline = ceil(now + remaining / 1000) + 5
        try:
            result = client("dynamodb").put_item(
                TableName=os.environ["DISPATCH_LOCK"],
                Item={"id": {"S": "tick"}, "busy_until": {"N": str(deadline)}},
                ConditionExpression="attribute_not_exists(#id) OR #until <= :now",
                ExpressionAttributeNames={"#id": "id", "#until": "busy_until"},
                ExpressionAttributeValues={":now": {"N": str(floor(now))}})
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return "busy"
            raise
        if result["ResponseMetadata"]["HTTPStatusCode"] != 200:
            raise RuntimeError("unconfirmed")
    except Exception:
        raise RuntimeError("dispatch-lock-failed") from None
    return handler(event, context)
'''


def configure(resources, *, armed, shared_pool):
    if type(shared_pool) is not bool or (shared_pool and armed is not True):
        raise ValueError("shared pool requires an armed stack")
    if not shared_pool:
        return
    tick = resources["Tick"]["Properties"]
    if tick.pop("ReservedConcurrentExecutions") != 1 or resources["Heartbeat"]["Properties"]["State"] != "DISABLED":
        raise ValueError("expected an armed dispatcher with a disabled schedule")
    resources["DispatchLock"] = resource("DynamoDB::Table", BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[dict(AttributeName="id", AttributeType="S")],
        KeySchema=[dict(AttributeName="id", KeyType="HASH")])
    policy, = resources["Role"]["Properties"]["Policies"]
    policy["PolicyDocument"]["Statement"].append(
        allow("dynamodb:PutItem", att("DispatchLock"), Condition={
            "ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["tick"]},
            "Null": {"dynamodb:LeadingKeys": "false"}}))
    tick["Environment"]["Variables"]["DISPATCH_LOCK"] = ref("DispatchLock")
    tick["Code"]["ZipFile"] += "\n" + WRAPPER
    tick["Handler"] = "index.serialized"
