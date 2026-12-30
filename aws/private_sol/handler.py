"""Private paired session. The only caller-controlled data are four votes and CAS bindings."""
from base64 import b64encode, b64decode
from functools import lru_cache
from hashlib import sha256
import json
import os
import re
from time import time
from uuid import UUID


@lru_cache
def service(name):
    import boto3
    return boto3.client(name)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


class Session:
    def __init__(self, sid):
        if not re.fullmatch("[a-f0-9]{64}", sid):
            raise PermissionError
        self.sid = sid
        self.bucket = os.environ["BUCKET"]
        self.prefix = "session/"+sid+"/"

    def get(self, path):
        from botocore.exceptions import ClientError
        try:
            r = service("s3").get_object(Bucket=self.bucket, Key=self.prefix+path)
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] in (403,404):
                raise PermissionError from None
            raise
        return json.loads(r["Body"].read()), r["ETag"]

    def save(self, path, data, etag=None):
        from botocore.exceptions import ClientError
        try:
            result = service("s3").put_object(Bucket=self.bucket, Key=self.prefix+path,
                Body=encode(data), ContentType="application/json",
                **({"IfMatch":etag} if etag else {"IfNoneMatch":"*"}))
            return result["ETag"]
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] in (409,412):
                raise ValueError("Concurrent change") from None
            raise

    def current(self):
        state, version = self.get("state.json")
        if state["status"] == "closed" or time() >= state["expires"]:
            raise PermissionError
        return state, version

    def launch(self, ticket):
        r = service("lambda").invoke(FunctionName=os.environ["WORKER"], InvocationType="Event",
            Payload=encode(dict(session=self.sid, ticket=ticket)))
        if r["StatusCode"] != 202:
            raise RuntimeError


def view(state):
    status = state["status"]
    if status in ("running","pending"):
        status = "failed" if time() - state["start"] > 600 else "pending"
    deck = b64encode(encode(state["deck"])).decode() if status == "ready" else None
    return dict(sources=state["sources"], index=len(state["decisions"]), revision=state["revision"],
                ticket=state["ticket"], status=status, deck=deck)


def choices(deck, answers):
    nodes = {node["id"]:node for node in deck["nodes"]}
    position = deck["root"]
    for pick in answers:
        if not position or pick not in nodes[position]["next"]:
            raise ValueError
        position = nodes[position]["next"][pick]
    if position:
        raise ValueError


def dispatch(session, body):
    if set(body) != {"op","index","revision","ticket","answers"}:
        raise ValueError
    op, ticket, answers = body["op"], body["ticket"], body["answers"]
    if (type(body["index"]) is not int or type(answers) is not list or len(answers)>8
            or any(v not in ("yes","no","skip","favourite") for v in answers)
            or (op!="commit" and answers)):
        raise ValueError
    s, version = session.current()
    if op == "state":
        return view(s)
    if op == "disconnect":
        for _ in range(3):
            try:
                session.save("state.json",dict(status="closed"),version)
                return {}
            except ValueError:
                s, version = session.current()
        raise ValueError
    if op == "commit" and s.get("last")==digest(body) and s["status"] in ("complete","available"):
        return view(s)
    if (body["index"] != len(s["decisions"]) or body["revision"] != s["revision"]
            or s["status"] == "complete" or str(UUID(ticket)) != ticket or UUID(ticket).version != 4):
        raise ValueError
    if op == "prepare" and s["status"] == "available":
        s.update(ticket=ticket, start=time(), status="pending")
        session.save("state.json",s,version)
    if s["ticket"] != ticket:
        raise ValueError
    if op == "commit":
        if s["status"] != "ready":
            raise ValueError
        choices(s.pop("deck"),answers)
        s["decisions"].append(answers)
        s.update(revision=digest([s["revision"],ticket,answers]), last=digest(body),
                 ticket="",status="complete" if len(s["decisions"])==len(s["sources"]) else "available")
        session.save("state.json",s,version)
    elif op in ("prepare","poll"):
        # Duplicate deliveries race for a single conditional write in the worker.
        if s["status"]=="pending" and time()-s["start"] < 120 and (
                op=="prepare" or time()-s["start"] > 10):
            session.launch(ticket)
    else:
        raise ValueError
    return view(s)


def response(status,data=None):
    return dict(statusCode=status, headers={"Content-Type":"application/json","Cache-Control":"no-store"},
                body=encode(data or {}).decode())


def gateway(event):
    try:
        if event["routeKey"] != "POST /review":
            return response(404)
        match=re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})",event["headers"].get("authorization",""))
        if not match:
            return response(401)
        raw = event["body"]
        if len(raw)>4096:
            return response(413)
        session=Session(sha256(match[1].encode()).hexdigest())
        return response(200,dispatch(session,json.loads(b64decode(raw) if event.get("isBase64Encoded") else raw)))
    except PermissionError:
        return response(403)
    except (KeyError, ValueError, TypeError, AttributeError):
        return response(409)
    except Exception:
        return response(503)


def bootstrap():
    key = os.environ["ENVELOPE"]
    blob = service("s3").get_object(Bucket=os.environ["BUCKET"],Key="setup/credential.bin")["Body"].read()
    clear = service("kms").decrypt(CiphertextBlob=blob, KeyId=key,
            EncryptionAlgorithm="RSAES_OAEP_SHA_256")["Plaintext"].decode()
    project, credential = json.loads(clear)
    if not project or not credential.startswith("sk-") or "admin" in credential[:12]:
        raise ValueError
    service("secretsmanager").put_secret_value(SecretId=os.environ["CREDENTIAL"],
            SecretString=clear,ClientRequestToken=sha256(blob).hexdigest())
    return {"installed":True}


def worker(session,ticket):
    s, version = session.current()
    if s["status"]!="pending" or s["ticket"]!=ticket or time()-s["start"]>300:
        return {"skipped":True}
    s["status"]="running"
    version=session.save("state.json",s,version)
    def authorized():
        return session.current()[1]==version
    def record(i, receipt):
        if not authorized():
            raise PermissionError
        session.save("receipt-"+str(i)+".json",receipt)
    project_key="WRITTEN_PROFILE_OPENAI_PROJECT"
    api_key="WRITTEN_PROFILE_OPENAI_API_KEY"
    phase="import"
    try:
        import engine
        phase="manifest"
        packet,_=session.get("input.json")
        if (digest(packet)!=s["manifest"] or packet["expires"]!=s["expires"]
                or packet["simulation"]!=s["simulation"] or
                [dict(id=r["id"],name=r["name"]) for r in packet["stages"]]!=s["sources"]):
            raise PermissionError
        phase="binding"
        binding=service("secretsmanager").get_secret_value(SecretId=os.environ["CREDENTIAL"])
        os.environ[project_key],os.environ[api_key]=json.loads(binding["SecretString"])
        phase="review"
        deck,cost=engine.generate(packet,s["decisions"],s["revision"],ticket,
            lambda i:session.get("receipt-"+str(i)+".json")[0],record,authorized)
        phase="install"
        if not authorized():
            raise PermissionError
        s["costs"].append(cost)
        s.update(status="ready",deck=deck)
    except Exception as err:
        # Never expose private evidence, model responses, paths or credentials.
        trace=err.__traceback__
        while trace.tb_next:
            trace=trace.tb_next
        s.update(status="failed",error=[phase,type(err).__name__,trace.tb_frame.f_code.co_name,trace.tb_lineno])
    finally:
        os.environ.pop(project_key,None)
        os.environ.pop(api_key,None)
    s["seconds"]=time()-s["start"]
    session.save("state.json",s,version)
    return {"status":s["status"]}


def lambda_handler(event,context):
    try:
        if "WORKER" in os.environ:
            return gateway(event)
        if event=={"bootstrap":True} and "ENVELOPE" in os.environ:
            return bootstrap()
        if set(event)=={"session","ticket"}:
            return worker(Session(event["session"]),event["ticket"])
    except Exception as err:
        return {"error":type(err).__name__}
    return {"ignored":True}
