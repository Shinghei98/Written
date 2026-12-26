"""CloudFormation for disposable, synthetic-only Written checks in us-east-1."""
import json
import re

REGION = "us-east-1"
PREFIX = "written-campus-staging"
LANES = ("inference", "pet", "origin")
IMAGES = ("inference", "art")
TAG = {"Key": "WrittenPurpose", "Value": "campus-synthetic-v1"}


def ref(name):
    return {"Ref": name}


def att(name, attribute="Arn"):
    return {"Fn::GetAtt": [name, attribute]}


def resource(kind, **properties):
    return {"Type": "AWS::" + kind, "Properties": properties}


def template(description, resources, outputs):
    context = "com.aws.cloudformation.Context"
    metadata = {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"},
                context: {"must": ["Only synthetic fixtures in the dedicated staging account.",
                                   "Never attach pilot credentials or run a queue consumer."]}}
    rules = {
        "ECS::TaskDefinition": ("One fixed-input check", "Pin the staging image digest and run once."),
        "IAM::Role": ("Separate task, pull and build privileges", "Scope trust and resources per job."),
        "EC2::SecurityGroup": ("Tasks initiate HTTPS connections", "No inbound access."),
        "ECR::Repository": ("Disposable images for tests", "Only staging images may be deleted here."),
        "SecretsManager::Secret": ("Test keys only", "Never use a production provider key."),
        "S3::Bucket": ("Temporary build source", "No public access or real profiles."),
        "CodeBuild::Project": ("Build both synthetic images", "Never expose any provider key."),
    }
    for definition in resources.values():
        kind = definition["Type"].split("::", 1)[1]
        if kind in rules:
            why, must = rules[kind]
            definition.setdefault("Metadata", {}).setdefault(context, dict(why=why, must=[must]))
    return dict(AWSTemplateFormatVersion="2010-09-09", Description=description, Metadata=metadata,
                Resources=resources, Outputs={k: {"Value": v} for k, v in outputs.items()})


def foundation():
    # No NAT gateway, peering, ingress, VPC endpoints, public load balancers or service loops.
    vpc = ref("Network")
    resources = {
        "Network": resource("EC2::VPC", CidrBlock="10.219.0.0/24", EnableDnsSupport=True,
                            EnableDnsHostnames=True),
        "Gateway": resource("EC2::InternetGateway"),
        "Attach": resource("EC2::VPCGatewayAttachment", VpcId=vpc, InternetGatewayId=ref("Gateway")),
        "Routes": resource("EC2::RouteTable", VpcId=vpc),
        "Internet": dict(resource("EC2::Route", RouteTableId=ref("Routes"),
                                  DestinationCidrBlock="0.0.0.0/0", GatewayId=ref("Gateway")),
                         DependsOn="Attach"),
        "Tasks": resource("EC2::SecurityGroup", GroupDescription="Written synthetic tasks outbound HTTPS",
                          VpcId=vpc, SecurityGroupEgress=[dict(IpProtocol="tcp", FromPort=443, ToPort=443,
                                                               CidrIp="0.0.0.0/0")]),
        "Cluster": resource("ECS::Cluster", ClusterSettings=[dict(Name="containerInsights", Value="disabled")]),
    }
    outputs = dict(Cluster=att("Cluster"), Group=att("Tasks", "GroupId"))
    for n in (0, 1):
        key = "Subnet" + str(n)
        resources[key] = resource("EC2::Subnet", VpcId=vpc, CidrBlock=f"10.219.0.{n * 128}/25",
                                  AvailabilityZone={"Fn::Select": [n, {"Fn::GetAZs": ""}]})
        resources["Route" + str(n)] = resource("EC2::SubnetRouteTableAssociation",
                                              SubnetId=ref(key), RouteTableId=ref("Routes"))
        outputs[key] = ref(key)
    for image in IMAGES:
        name = image.title() + "Images"
        rules = [dict(rulePriority=1, description="Cap the number of test builds",
                      selection=dict(tagStatus="any", countType="imageCountMoreThan", countNumber=8),
                      action=dict(type="expire"))]
        resources[name] = resource("ECR::Repository", RepositoryName=f"{PREFIX}/{image}",
                                   ImageTagMutability="IMMUTABLE",
                                   EncryptionConfiguration={"EncryptionType": "AES256"},
                                   LifecyclePolicy={"LifecyclePolicyText": json.dumps({"rules": rules})},
                                   EmptyOnDelete=True)
        outputs[image.title() + "Uri"] = att(name, "RepositoryUri")
    return template("Written campus staging. Synthetic ECS tasks only.", resources, outputs)


def allow(actions, target, **kw):
    return dict(Effect="Allow", Action=actions, Resource=target, **kw)


def role(account, statements):
    trust = dict(Effect="Allow", Principal={"Service": "ecs-tasks.amazonaws.com"},
                 Action="sts:AssumeRole", Condition={
                     "StringEquals": {"aws:SourceAccount": account},
                     "ArnLike": {"aws:SourceArn": f"arn:aws:ecs:{REGION}:{account}:*"}})
    return resource("IAM::Role", AssumeRolePolicyDocument=dict(Version="2012-10-17", Statement=[trust]),
                    Policies=[dict(PolicyName="WrittenSynthetic", PolicyDocument=dict(
                        Version="2012-10-17", Statement=statements))])


def registry(account, image):
    if not re.fullmatch("[0-9]{12}", account) or image not in (*IMAGES, "integration"):
        raise ValueError("Invalid registry")
    return f"{account}.dkr.ecr.{REGION}.amazonaws.com/{PREFIX}/{image}"


def bedrock_role(account):
    return role(account, [
        allow("bedrock-mantle:CreateInference",
              f"arn:aws:bedrock-mantle:{REGION}:{account}:project/default",
              Condition={"StringEquals": {"bedrock-mantle:Model": [
                  "openai.gpt-6-luna", "openai.gpt-6.2-sol"]}})])


def tasks(account, images, live=(), secrets=None):
    """Image references are pinned to ECR digests. No credentials in offline definitions."""
    if not re.fullmatch("[0-9]{12}", account) or not set(live).issubset(LANES):
        raise ValueError("invalid account or workload")
    secrets = secrets or {}
    if set(secrets) != set(live).difference({"inference"}):
        raise ValueError("Supply exactly the selected live artwork secret ARNs")
    resources, outputs = {}, {}
    for lane in live or LANES:
        name = lane.title()
        mode = "live" if live else "offline"
        inference = lane == "inference"
        key = "inference" if inference else "art"
        image = images[key]
        if not re.fullmatch(re.escape(registry(account, key)) + r"@sha256:[a-f0-9]{64}", image):
            raise ValueError("A digest in the selected account and region is required")
        repo = image.split("/", 1)[1].split("@")[0]
        logs = name + "Logs"
        resources[logs] = resource("Logs::LogGroup", RetentionInDays=7)
        outputs[logs] = ref(logs)
        execution = [
            allow("ecr:GetAuthorizationToken", "*"),
            allow(["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
                  f"arn:aws:ecr:{REGION}:{account}:repository/{repo}"),
            allow(["logs:CreateLogStream", "logs:PutLogEvents"], att(logs)),
        ]
        container = dict(
            Name=lane, Image=image, Essential=True, User="65534:65534",
            Command=[mode] if inference else [lane] + (["--live"] if live else []),
            LinuxParameters={"Capabilities": {"Drop": ["ALL"]}},
            LogConfiguration=dict(LogDriver="awslogs", Options={
                "awslogs-group": ref(logs), "awslogs-region": REGION, "awslogs-stream-prefix": "check"}))
        props = dict(Cpu="512", Memory="1024", RequiresCompatibilities=["FARGATE"],
                     NetworkMode="awsvpc", RuntimePlatform=dict(CpuArchitecture="X86_64",
                                                               OperatingSystemFamily="LINUX"),
                     ExecutionRoleArn=att(name + "Pull"), ContainerDefinitions=[container])
        if inference and live:
            resources["InferenceRuntime"] = bedrock_role(account)
            props["TaskRoleArn"] = att("InferenceRuntime")
        if not inference:
            # The normal artwork entrypoint polls Supabase. Never launch it in this stack.
            container["EntryPoint"] = ["python", "-B", "tools/staging_art.py"]
            if live:
                arn = secrets[lane]
                path = f"arn:aws:secretsmanager:{REGION}:{account}:secret:written/staging/{lane}"
                if not re.fullmatch(re.escape(path) + r"-[a-zA-Z0-9]{6}", arn):
                    raise ValueError("Expected a dedicated Written staging secret")
                execution.append(allow("secretsmanager:GetSecretValue", arn))
                container["Secrets"] = [dict(Name="WRITTEN_" + lane.upper() + "_API_KEY", ValueFrom=arn)]
        resources[name + "Pull"] = role(account, execution)
        resources[name + "Job"] = resource("ECS::TaskDefinition", **props)
        outputs[name + "Job"] = ref(name + "Job")
    return template("Written " + mode + " fixed-input tests. No polling or production connections.",
                    resources, outputs)
