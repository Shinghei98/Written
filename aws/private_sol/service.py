"""Print the private Written service template. No network or credentials needed.

Use a different S3 key per ZIP release. Only the initial credential setup uses
--envelope. Regenerate without it to remove all setup permissions.
"""
import argparse
import json
import re


def ref(name):
    return {"Ref": name}


def sub(value):
    return {"Fn::Sub": value}


def arn(name):
    return {"Fn::GetAtt": [name, "Arn"]}


def resource(kind, why, must, **properties):
    return {"Type": "AWS::" + kind,
            "Metadata": {"com.aws.cloudformation.Context": {"why": why, "must": [must]}},
            "Properties": properties}


def allow(resource_arn, *actions):
    return {"Effect": "Allow", "Resource": resource_arn, "Action": list(actions)}


def role(statements, why, constraint):
    trust = {"Effect": "Allow", "Action": "sts:AssumeRole",
             "Principal": {"Service": "lambda.amazonaws.com"}}
    return resource(
        "IAM::Role", why, constraint,
        AssumeRolePolicyDocument={"Version": "2012-10-17", "Statement": [trust]},
        Policies=[{"PolicyName": "PrivateReview",
                   "PolicyDocument": {"Version": "2012-10-17", "Statement": statements}}],
    )


def template(bucket, key, credential, envelope=None):
    # These values are interpolated into IAM resources. Never accept wildcard
    # ARNs, CloudFormation expressions or the credential value itself.
    prefix = r"arn:aws(?:-[a-z0-9-]+)?:"
    region_account = r":[a-z0-9-]+:[0-9]{12}:"
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
        raise ValueError("Expected a private S3 bucket name")
    if (not re.fullmatch(r"[a-zA-Z0-9_./+=-]{1,1024}", key) or key.startswith("session/")
            or key == "setup/credential.bin" or {"", ".", ".."} & set(key.split("/"))):
        raise ValueError("Expected a versioned S3 code object key outside the session prefix")
    if not re.fullmatch(prefix + "secretsmanager" + region_account + r"secret:[\w/+=.@-]+", credential):
        raise ValueError("Expected a Secrets Manager secret ARN")
    if envelope is not None and not re.fullmatch(
            prefix + "kms" + region_account + r"key/[a-zA-Z0-9-]+", envelope):
        raise ValueError("Expected a KMS key ARN")

    objects = "arn:${AWS::Partition}:s3:::" + bucket + "/"
    session = allow(sub(objects + "session/*"), "s3:GetObject", "s3:PutObject")
    gateway = [session, allow(arn("Worker"), "lambda:InvokeFunction")]
    worker = [session, allow(credential, "secretsmanager:GetSecretValue")]
    worker_env = {"BUCKET": bucket, "CREDENTIAL": credential}
    if envelope is not None:
        worker_env["ENVELOPE"] = envelope
        worker.extend([
            allow(sub(objects + "setup/credential.bin"), "s3:GetObject"),
            allow(envelope, "kms:Decrypt"),
            allow(credential, "secretsmanager:PutSecretValue"),
        ])

    def function(role_name, memory, timeout, env, why, constraint):
        return resource(
            "Lambda::Function", why, constraint,
            Runtime="python3.12", Architectures=["x86_64"], Handler="entry.lambda_handler",
            Code={"S3Bucket": bucket, "S3Key": key}, Role=arn(role_name),
            MemorySize=memory, Timeout=timeout, Environment={"Variables": env},
        )

    resources = {
        "WorkerRole": role(worker, "Access the private session and the model credential.",
                           "Remove bootstrap grants after initial setup."),
        "GatewayRole": role(gateway, "Read and write sessions and start a private worker.",
                            "No credential access, bucket listing or log writes."),
        "Worker": function("WorkerRole", 2048, 480, worker_env,
                           "Build a complete review asynchronously.",
                           "Only the gateway can start reviews through this API."),
        "WorkerEvents": resource(
            "Lambda::EventInvokeConfig", "Avoid duplicate generation after a function error.",
            "Keep automatic function error retries disabled.",
            FunctionName=ref("Worker"), Qualifier="$LATEST", MaximumRetryAttempts=0,
        ),
        "Gateway": function(
            "GatewayRole", 1024, 25, {"BUCKET": bucket, "WORKER": ref("Worker")},
            "Check bearer authorization before accepting work or returning session data.",
            "Never accept a worker action directly from the HTTP request.",
        ),
        "Api": resource(
            "ApiGatewayV2::Api", "Serve the private app over HTTPS.",
            "Expose only the review route.", Name=ref("AWS::StackName"), ProtocolType="HTTP",
        ),
        "InvokeGateway": resource(
            "Lambda::Permission", "Allow this API to invoke the gateway.",
            "Scope to this account, API, stage, method and path.",
            Action="lambda:InvokeFunction", FunctionName=ref("Gateway"),
            Principal="apigateway.amazonaws.com", SourceAccount=ref("AWS::AccountId"),
            SourceArn=sub("arn:${AWS::Partition}:execute-api:${AWS::Region}:"
                          "${AWS::AccountId}:${Api}/$default/POST/review"),
        ),
        "Integration": resource(
            "ApiGatewayV2::Integration", "Forward HTTP events to the gateway handler.",
            "Preserve HTTP API v2 headers and body.",
            ApiId=ref("Api"), IntegrationType="AWS_PROXY", IntegrationMethod="POST",
            IntegrationUri=arn("Gateway"), PayloadFormatVersion="2.0", TimeoutInMillis=29000,
        ),
        "Review": resource(
            "ApiGatewayV2::Route", "Authenticate the bearer in the gateway function.",
            "Keep the worker off the public route.",
            ApiId=ref("Api"), RouteKey="POST /review", AuthorizationType="NONE",
            Target=sub("integrations/${Integration}"),
        ),
        "Stage": resource(
            "ApiGatewayV2::Stage", "Publish the throttled review endpoint at the API root.",
            "Do not log request data.",
            ApiId=ref("Api"), StageName="$default", AutoDeploy=True,
            DefaultRouteSettings={"ThrottlingBurstLimit": 20, "ThrottlingRateLimit": 10},
        ),
    }
    resources["Stage"]["DependsOn"] = ["Review", "InvokeGateway", "WorkerEvents"]
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Private Written TestFlight review API and asynchronous deck generation. "
                       "Bearer checks occur in the gateway. Request logging is disabled.",
        "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"}},
        "Resources": resources,
        "Outputs": {"Worker": {"Value": ref("Worker")}, "Api": {"Value": ref("Api")}},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True, help="private session and code bucket")
    parser.add_argument("--key", required=True, help="versioned ZIP key")
    parser.add_argument("--credential", required=True, help="Secrets Manager ARN")
    parser.add_argument("--envelope", help="initial setup only, KMS envelope key ARN")
    print(json.dumps(template(**vars(parser.parse_args())), indent=2))
