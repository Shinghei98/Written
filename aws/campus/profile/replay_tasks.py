"""Dedicated cloud worker and a separate short-lived client for written-replay."""
import re
from worker_task import stacks, template

PROJECT = "cijwovvfnudkphjhlvxs"


def worker(account, digest, vpc, password, anon):
    doc = template(account, digest, PROJECT, "aws-0-us-east-1.pooler.supabase.com",
                   password, anon, vpc, pipeline="campus-us-sol61")
    resources = doc["Resources"]
    # Read applied quota, with no permission to run a model even if code regresses.
    resources["Worker"] = stacks.role(account, [stacks.allow("servicequotas:GetServiceQuota", "*")])
    task, = resources["Task"]["Properties"]["ContainerDefinitions"]
    task["Environment"].append(dict(Name="WRITTEN_PROFILE_REPLAY",Value="synthetic-chess-v1"))
    doc["Outputs"].update(ExecutionRole={"Value":stacks.att("Pull")}, TaskRole={"Value":stacks.att("Worker")})
    return doc


def client(account, digest, secret):
    reg = stacks.REGION
    prefix = f"arn:aws:secretsmanager:{reg}:{account}:secret:written/staging/profile/client-"
    if not re.fullmatch(re.escape(prefix)+"[a-zA-Z0-9]{6}",secret) or not re.fullmatch("sha256:[a-f0-9]{64}",digest):
        raise ValueError("invalid test client binding")
    image = stacks.registry(account,"inference")+"@"+digest
    pull = stacks.role(account, [
        stacks.allow("ecr:GetAuthorizationToken","*"),
        stacks.allow(["ecr:BatchCheckLayerAvailability","ecr:GetDownloadUrlForLayer","ecr:BatchGetImage"],
                     f"arn:aws:ecr:{reg}:{account}:repository/{stacks.PREFIX}/inference"),
        stacks.allow(["logs:CreateLogStream","logs:PutLogEvents"],stacks.att("Logs")),
        stacks.allow("secretsmanager:GetSecretValue",secret)])
    container = dict(Name="client",Image=image,Essential=True,User="65534:65534",ReadonlyRootFilesystem=True,
                     EntryPoint=["python","-B","-c"],Command=["raise SystemExit(2)"],
                     Secrets=[dict(Name="WRITTEN_TEST_LOGIN",ValueFrom=secret)],
                     LinuxParameters={"Capabilities":{"Drop":["ALL"]}},
                     LogConfiguration=dict(LogDriver="awslogs",Options={"awslogs-group":stacks.ref("Logs"),
                         "awslogs-region":reg,"awslogs-stream-prefix":"profile-client"}))
    resources = dict(Logs=stacks.resource("Logs::LogGroup",RetentionInDays=1),Pull=pull,
        Task=stacks.resource("ECS::TaskDefinition",Cpu="256",Memory="512",NetworkMode="awsvpc",
                    RequiresCompatibilities=["FARGATE"],RuntimePlatform=dict(CpuArchitecture="X86_64",
                    OperatingSystemFamily="LINUX"),ExecutionRoleArn=stacks.att("Pull"),ContainerDefinitions=[container]))
    return stacks.template("Synthetic profile client for written-replay",resources,
                           dict(Task=stacks.ref("Task"),Logs=stacks.ref("Logs")))
