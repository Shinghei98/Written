"""Render isolated replay resources. No request can select an account, job or model."""
import inspect
import json
from pathlib import Path
import re
from aws.campus.dispatch import stacks_phone
from aws.campus.joint import artwork
import dispatch_task
import integrated
import profile_store
import replay_tasks
import stacks

PROJECT = replay_tasks.PROJECT
PROFILE_IMAGE = json.loads((Path(__file__).parents[1] / "profile/dispatch-verified.json").read_text())["deployment"]["workerImage"]
ART_IMAGE = stacks_phone.DIGEST


def profile_command():
    # The image is immutable. Only the broker, login and database names change.
    source = inspect.getsource(profile_store.connect)
    for old, new in (("written_profile_job", "written_joint_profile_job"),
                     ("written_profile_worker", "written_joint_worker"),
                     ("written_profile_replay", "written_unified")):
        if old not in source:
            raise ValueError("profile connection changed")
        source = source.replace(old, new)
    src = """from profile_store import Store, PIPELINES, CA, contextmanager, re, psycopg, profile_replay
import profile_storage, profile_worker, os
if os.environ.get("WRITTEN_PROFILE_REF") != profile_replay.PROJECT or os.environ.get("WRITTEN_PROFILE_REPLAY") != "synthetic-chess-v1":
    raise RuntimeError("target")
profile_storage._ENDPOINT="/functions/v1/joint-profile-archive"
""" + source + """
profile_worker.connect=connect
raise SystemExit(profile_worker.main())
"""
    compile(src, "<profile>", "exec")
    return src


def arn(account, secret, path):
    prefix = f"arn:aws:secretsmanager:us-east-1:{account}:secret:written/staging/"
    if not re.fullmatch("[0-9]{12}", account) or not re.fullmatch(
            re.escape(prefix) + path + r"-[A-Za-z0-9]{6}", secret):
        raise ValueError("secret scope")
    return secret


def task(account, tag, vpc, lane, secrets, *, live=False):
    if (lane not in ("profile", "client", "pet", "origin") or type(live) is not bool
            or not re.fullmatch("[a-f0-9]{8}",tag) or not re.fullmatch("vpc-[a-f0-9]{17}", vpc)):
        raise ValueError("replay target")
    credential = arn(account,secrets[lane],f"joint-{tag}/{lane}")
    if lane in ("profile","client"):
        if live:
            raise ValueError("profile model access disabled")
        # Use the restricted template and replace the validated fixture-only
        # login binding in both the execution role and ECS secret reference.
        stub = f"arn:aws:secretsmanager:us-east-1:{account}:secret:written/staging/profile/"
        stub += ("password" if lane=="profile" else "client") + "-AAAAAA"
        if lane=="client":
            doc = replay_tasks.client(account, PROFILE_IMAGE, stub)
        else:
            doc = replay_tasks.worker(account, PROFILE_IMAGE, vpc, stub, arn(account,secrets["anon"],"profile/anon"))
            c, = doc["Resources"]["Task"]["Properties"]["ContainerDefinitions"]
            c.update(EntryPoint=["python","-B","-c"], Command=[profile_command()])
        raw = json.dumps(doc)
        if raw.count(stub)!=2:
            raise ValueError("invalid credential template")
        return json.loads(raw.replace(stub,credential))
    res = integrated.task(account, ART_IMAGE)["Resources"]
    config, = res["Job"]["Properties"]["ContainerDefinitions"]
    credentials = {"WRITTEN_DATABASE_URL":credential}
    if live:
        credentials["WRITTEN_"+lane.upper()+"_API_KEY"] = arn(account,secrets[lane+"_artist"],lane)
    policy, = res["Pull"]["Properties"]["Policies"]
    policy["PolicyDocument"]["Statement"].append(stacks.allow("secretsmanager:GetSecretValue",list(credentials.values())))
    config.update(Name=lane, EntryPoint=["python","-B","-c"],
                  Command=[artwork.worker(lane,live=live,retain=live)],
                  Secrets=[dict(Name=k,ValueFrom=v) for k,v in credentials.items()])
    return stacks_phone.template("One isolated "+lane+" sticker task for Written staging.",res,
        dict(Job=stacks.ref("Job"),Pull=stacks.att("Pull"),Logs=stacks.ref("Logs")))


def launcher(account, tag, cluster, group, subnets, tasks, lane, secrets):
    if not re.fullmatch(r"[a-f0-9]{8}",tag):
        raise ValueError("tag")
    if lane=="profile":
        p=tasks["profile"]
        secret = arn(account,secrets["clock"],"profile/dispatch-"+tag)
        doc = dispatch_task.template(account,cluster,group,subnets,PROJECT,secret,
                                     p["Task"],p["ExecutionRole"],p["TaskRole"])
        old,new="written_profile_dispatch","written_joint_profile_dispatch"
        started,scoped="written-profile","written-joint-profile"
    elif lane=="art":
        secret=arn(account,secrets["artclock"],"joint-"+tag+"/artclock")
        doc=stacks_phone.launcher(account,cluster,group,subnets,PROJECT,secret,
                                  tasks["pet"],tasks["origin"],enabled=False)
        doc["Resources"]["Permit"]["Properties"]["SourceAccount"]=account
        old,new="written_sticker_dispatch","written_joint_sticker_dispatch"
        started,scoped="written-stickers-","written-joint-"
    else:
        raise ValueError("lane")
    code=doc["Resources"]["Tick"]["Properties"]["Code"]
    if code["ZipFile"].count(old)!=1 or started not in code["ZipFile"]:
        raise ValueError("dispatcher changed")
    code["ZipFile"]=code["ZipFile"].replace(old,new).replace(started,scoped)
    if lane=="profile":
        code["ZipFile"]=code["ZipFile"].replace("written_profile_heartbeat","written_joint_profile_heartbeat")
    if lane=="art":
        code["ZipFile"] += "\n_original=handler\ndef handler(event,context):\n    summary=_original(event,context)\n    print(json.dumps(summary))\n    return summary\n"
    return doc
