"""One isolated hosted profile rehearsal operation. Never accept external images or URLs."""
import base64
from contextlib import closing, contextmanager
from hashlib import sha256
from http.client import HTTPSConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
from uuid import UUID
import zlib

from PIL import Image

import smoke


HOST = "cijwovvfnudkphjhlvxs.supabase.co"
BUCKET = "library-photos"
FILES = ("internal-import.json", "0"*32 + ".jpg")
ACTIONS = ("submit", "request", "verify", "cleanup")
RPC = "/rest/v1/rpc/written_test_profile_"
LIMIT = 1024**2
_PINNED_JPEG = None


def photo():
    if _PINNED_JPEG is not None:
        return base64.b64decode(_PINNED_JPEG, validate=True)
    stream = BytesIO()
    with Image.open(BytesIO(base64.b64decode(smoke.board().split(",")[1]))) as image:
        image.convert("RGB").save(stream, "JPEG", quality=95)
    return stream.getvalue()


def marker(owner):
    return json.dumps(dict(build="77", owner_id=str(owner), purpose="private_profile_evaluation",
                           schema="written-internal-import-v1"), sort_keys=True, separators=(",", ":")).encode()


def require(ok):
    if not ok:
        raise ValueError("replay-check")


def credentials():
    require({k for k in os.environ if k.startswith("WRITTEN_TEST_")} == {"WRITTEN_TEST_LOGIN"})
    cfg = json.loads(os.environ.pop("WRITTEN_TEST_LOGIN"))
    require(set(cfg) == {"key", "owner", "other", "import_id"}
            and re.fullmatch(r"sb_publishable_[a-zA-Z0-9_-]+", cfg["key"]))
    for user in (cfg["owner"], cfg["other"]):
        require(set(user) == {"email","id","pw"} and re.fullmatch(
            r"[a-zA-Z0-9._+-]+@example\.com", user["email"]) and isinstance(user["pw"], str) and user["pw"])
    require(cfg["owner"]["email"].lower() != cfg["other"]["email"].lower())
    ids = {cfg["owner"]["id"], cfg["other"]["id"], cfg["import_id"]}
    require(len(ids) == 3 and all(str(UUID(uid)) == uid and UUID(uid).int for uid in ids))
    return cfg


class ResponseError(Exception):
    pass


class Session:
    def __init__(self, key):
        self.key, self.token = key, None

    def call(self, method, path, body=None, *, mime=None, binary=False, denied=False, missing=False):
        headers = {"apikey": self.key, "Cache-Control":"no-store"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if isinstance(body, dict):
            body, mime = json.dumps(body).encode(), "application/json"
        if mime:
            headers["Content-Type"] = mime
        with closing(HTTPSConnection(HOST, timeout=15)) as conn:
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            status = response.status
            data = response.read(LIMIT+1)
            require(len(data) <= LIMIT)
        if missing or (denied and binary):
            if status == 400:
                err = json.loads(data)
                if str(err.get("statusCode")) == "404" or err.get("code") == "NoSuchKey":
                    return None
                if denied and (str(err.get("statusCode")) == "403" or err.get("code") == "AccessDenied"):
                    return None
            if status == 404 or (denied and status == 403):
                return None
            raise ResponseError(status)
        if status // 100 != 2:
            raise ResponseError(status)
        return data if binary else json.loads(data) if data else None

    @contextmanager
    def login(self, identity):
        auth = self.call("POST", "/auth/v1/token?grant_type=password",
                         dict(email=identity["email"], password=identity["pw"]))
        self.token = auth["access_token"]
        try:
            require(isinstance(self.token, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", self.token))
            user = self.call("GET", "/auth/v1/user")
            require(user["id"] == auth["user"]["id"] == identity["id"]
                    and user["email"].lower() == identity["email"].lower())
            yield self
        finally:
            try:
                self.call("POST", "/auth/v1/logout?scope=local")
            finally:
                self.token = None


def run(action, report):
    cfg = credentials()
    uid = cfg["owner"]["id"]
    paths = [uid + "/" + name for name in FILES]
    uploads = "/storage/v1/object/" + BUCKET
    reads = "/storage/v1/object/authenticated/" + BUCKET + "/"
    args = {"p_import":cfg["import_id"]}
    report["step"] = "login"
    with Session(cfg["key"]).login(cfg["owner"]) as owner:
        if action == "cleanup":
            report["step"] = "delete"
            owner.call("DELETE", uploads, {"prefixes":paths})
            for path in paths:
                owner.call("GET", reads + path, missing=True)
            report.update(absent=2, step="logout")
            return
        with Session(cfg["key"]).login(cfg["other"]) as other:
            report.update(authenticated=2)
            if action in ("submit", "request"):
                files = (marker(uid), photo())
                for path, data, mime in zip(paths, files, ("application/json","image/jpeg"), strict=True):
                    if action == "submit":
                        report["step"] = "upload"
                        owner.call("POST", uploads + "/" + path, data, mime=mime)
                    report["step"] = "readback"
                    require(owner.call("GET", reads + path, binary=True) == data)
                    report["step"] = "isolation"
                    other.call("GET", reads + path, binary=True, denied=True)
                report.update(objects=2, storageIsolated=True, step="request")
                require(owner.call("POST", RPC+"request", args) is True)
                report["accepted"] = True
            elif action == "verify":
                report["step"] = "review"
                first = owner.call("POST", RPC+"review", args)
                require(first["ready"] is True and not first.get("unavailable")
                        and isinstance(first["items"], list)
                        and any(item.get("label") == "playing chess" for item in first["items"]))
                report["step"] = "isolation"
                denied = other.call("POST", RPC+"review", args)
                require(denied == {"ready":False, "items":[]})
                require(other.call("POST", RPC+"request", args) is False)
                report["step"] = "repeat-read"
                require(owner.call("POST", RPC+"review", args) == first)
                report.update(ready=True, matched=True, reviewIsolated=True, requestIsolated=True, stable=True)
            else:
                raise ValueError("mode")
            report["step"] = "logout"


def main(argv):
    report = {"status":"failed", "step":"configuration"}
    try:
        require(len(argv) == 1 and argv[0] in ACTIONS)
        run(argv[0], report)
        report.update(status="ok", step="complete")
    except ResponseError as error:
        if type(error.args[0]) is int:
            report["httpStatus"] = error.args[0]
    except Exception:
        pass
    print(json.dumps(report, separators=(",", ":")))
    return int(report["status"] != "ok")


def embedded_command(action):
    """Return one Python -c argument for a fixture-only task, never its credentials."""
    require(action in ACTIONS)
    # Pin the exact JPEG hashed by the SQL seed. A different Pillow/libjpeg
    # build in Fargate must not change the bytes under a frozen manifest.
    source = Path(__file__).read_text()
    placeholder = "\n_PINNED_JPEG = None\n"
    require(source.count(placeholder) == 1)
    pinned = base64.b64encode(photo()).decode()
    data = source.replace(placeholder, f"\n_PINNED_JPEG = {pinned!r}\n").encode()
    encoded = base64.b64encode(zlib.compress(data, 9)).decode()
    command = ("import base64,hashlib,zlib\n"
               f"src=zlib.decompress(base64.b64decode('{encoded}',validate=True))\n"
               f"if hashlib.sha256(src).hexdigest()!='{sha256(data).hexdigest()}':raise RuntimeError('code')\n"
               "env={'__name__':'replay_client'}\n"
               "exec(compile(src,'client.py','exec'),env)\n"
               f"raise SystemExit(env['main']([{action!r}]))")
    require(len(command) <= 7400)
    return command


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
