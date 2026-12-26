"""JSON-lines transport for the offline Swift test. No URL, credentials or socket.

The app supplies the actual marker and checkerboard. Auth, models and
art generation are simulated. Admission, profile, Storage policies and
sticker operations use the same tagged SQL in fresh in-memory PostgreSQL.
"""
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
from uuid import uuid4
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
CAMPUS = ROOT / "aws/campus"
sys.path[:0] = [str(p) for p in (ROOT, ROOT/"semantic/src", CAMPUS, CAMPUS/"inference",
                CAMPUS/"profile", CAMPUS/"artflow", CAMPUS/"integration", CAMPUS/"hosted", CAMPUS/"dispatch")]
os.environ.update(AWS_EXECUTION_ENV="AWS_ECS_FARGATE", AWS_REGION="us-east-1",
                  WRITTEN_PROFILE_MODE="campus-us-sol61")

from aws.campus.joint import test_database as joint
from aws.campus.joint.test_phone import Database, NS
from aws.campus.profile.replay import client

EMAIL = "joint-ios@example.com"
TOKEN = "phone.test.token"
RPC = f"/rest/v1/rpc/{NS}_"
OBJECT = "/storage/v1/object/"
ARGS = {
    "profile_request": ("p_import",),
    "profile_review": ("p_import",),
    "personality_story_status": ("p_import_id",),
    "memory_hometown": (),
    "personality_claim_evidence": ("p_import_id", "p_id", "p_receipt"),
    "edit_personality_claim": ("p_import_id", "p_id", "p_receipt", "p_operation", "p_value", "p_edit_id"),
    "personality_origin_art": ("p_import_id",),
    "pet_sticker": ("p_import_id", "p_action", "p_scope"),
    "save_memory_hometown": ("p_city", "p_country"),
}


class Phone(Database):
    def setUp(self):
        super().setUp()
        self.sql("alter table storage.objects add column uploaded bytea")
        self.sql("update auth.users set email=$1 where id=$2", [EMAIL, self.owner])
        self.tokens = dict(profile=joint.dispatch.configure(self.sql, NS, joint.contract.US),
                           sticker=uuid4().hex + uuid4().hex)
        self.sql(f"""insert into {NS}.sticker_dispatch_config(token_sha,enabled_until,pet_checked_until)
            values(sha256(convert_to($1,'UTF8')),now()+interval '1 hour',now()+interval '1 hour')""",
            [self.tokens["sticker"]])
        self.user = dict(id=self.owner, email=EMAIL, app_metadata={"written_test": "profile-v1"})
        self.active = False
        self.pending = False
        self.published = False

    def storage(self, method, path, data):
        bucket = client.BUCKET + "/"
        if method == "DELETE" and path == client.BUCKET:
            paths = json.loads(data)["prefixes"]
            self.assertCountEqual(paths, [self.owner + "/" + name for name in client.FILES])
            for name in paths:
                self.scoped("authenticated", "delete from storage.objects where name=$1", [name], uid=self.owner)
            return 200, []
        if method == "GET":
            bucket = "authenticated/" + bucket
        if not path.startswith(bucket + self.owner + "/"):
            return 403, {}
        name = path.removeprefix(bucket)
        filename = name.split("/", 1)[1]
        if filename not in self.contents:
            return 403, {}
        lookup = "select encode(uploaded,'hex') as hex from storage.objects where name=$1"
        rows = self.scoped("authenticated", lookup, [name], uid=self.owner)
        if method == "GET":
            if not rows:
                return 404, {"statusCode":"404", "code":"NoSuchKey"}
            return 200, bytes.fromhex(rows[0]["hex"])
        if method != "POST" or data != self.contents[filename]:
            return 400, {}
        if rows:
            return 409, {"statusCode":"409", "code":"Duplicate"}
        self.scoped("authenticated", """insert into storage.objects
                (bucket_id,name,owner_id,version,metadata,uploaded)
                values ('library-photos',$1,$2,'1',jsonb_build_object('size',$3::int),decode($4,'hex'))""",
                [name, self.owner, len(data), data.hex()], uid=self.owner)
        self.assertEqual(self.scoped("authenticated", lookup, [name], uid=self.other), [])
        return 200, {"Key":path}

    def signal(self, lane="sticker"):
        return self.scoped("anon", f"select public.{NS}_{lane}_dispatch($1) as due",
                           [self.tokens[lane]])[0]["due"]

    def publish_profile(self):
        self.assertTrue(self.signal("profile"))

        def read(name, *, version):
            ticket = self.sql(f"select ticket from {NS}.campus_profile_runs")[0]["ticket"]
            grant = self.scoped("service_role", f"select public.{NS}_profile_archive_path($1,$2) as obj",
                                [ticket, name])[0]["obj"]
            self.assertEqual(grant, dict(path=self.owner+"/"+name, version=version, bytes=len(self.contents[name])))
            row, = self.sql("select encode(uploaded,'hex') as hex from storage.objects where name=$1", [grant["path"]])
            return bytes.fromhex(row["hex"])

        store = joint.profile_store.Store(self, pipeline=joint.contract.US)
        store._schema = NS
        archive = Mock()
        archive.read.side_effect = read
        sent = Mock(side_effect=joint.profile_replay.send)
        with redirect_stdout(StringIO()), patch.object(joint.job.job.prep.shutil, "which", return_value=None):
            result = joint.contract.worker.run_once(
                store, lambda owner, ticket: archive, check=lambda **kw: None,
                provider_factory=lambda verify: joint.contract.BedrockProvider(verify=verify, send=sent))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(sent.call_count, 2)
        self.assertEqual(self.rpc("profile_review", self.batch, uid=self.other), {"ready":False, "items":[]})
        self.assertTrue(self.rpc("profile_request", self.batch))
        self.assertFalse(self.signal("profile"))
        # The dispatcher also renews the opt-in window before the first sticker request.
        self.assertEqual(self.signal(), dict(pet=False, origin=False))
        self.assertEqual(self.sql(f"select count(*)::int as n from {NS}.personality_claim_reports"), [{"n":1}])
        self.pending, self.published = False, True

    def finish_art(self):
        for lane, label, size in (("origin", "Gateway Arch", (384,576)), ("pet", "description", (512,512))):
            if not self.signal()[lane]:
                continue
            row, = self.scoped(f"{NS}_{lane}", f"select * from {NS}.lease_{lane}_art()")
            query = f"select {NS}.finish_{lane}_art($1,$2,decode($3,'hex')) as ok"
            for first in (True, False):
                self.assertEqual(self.scoped(f"{NS}_{lane}", query,
                                 [row["ticket"], label, joint.png(*size)]), [{"ok":first}])
            self.assertIsNone(self.rpc("personality_origin_art", self.batch, uid=self.other))
            self.assertIsNone(self.rpc("pet_sticker", self.batch, uid=self.other))

    def endpoint(self, name, body):
        if name == "admission" and not body:
            self.assertIsNone(self.rpc(name, uid=self.other))
            return 200, self.rpc(name)
        if name == "pet_sticker":
            body.setdefault("p_scope", None)
            body.setdefault("p_action", "status")
        if name not in ARGS or set(body) != set(ARGS[name]):
            return 400, {}
        args = [body[key] for key in ARGS[name]]
        if name == "personality_story_status":
            self.assertEqual(self.rpc_rows(name, *args, uid=self.other), [])
            rows = self.rpc_rows(name, *args)
            if self.pending and rows:
                self.assertFalse(rows[0]["completed"])
                self.publish_profile()
            return 200, rows
        if name == "edit_personality_claim":
            self.assertFalse(self.rpc(name, *args, uid=self.other))
            return 200, self.rpc(name, *args)
        if name in ("memory_hometown", "personality_claim_evidence"):
            self.assertIsNone(self.rpc(name, *args, uid=self.other))
        if name == "profile_request":
            self.assertFalse(self.rpc(name, *args, uid=self.other))
            if self.sql("select count(*)::int as n from storage.objects")[0]["n"] != 2:
                return 200, False
        result = self.rpc(name, *args)
        if name == "profile_request":
            if result and not self.published:
                self.pending = True
            return 200, result
        if name == "profile_review":
            if self.pending and body["p_import"] == self.batch:
                self.assertFalse(result["ready"])
                self.publish_profile()  # Return this poll's pending result before showing the committed one.
            return 200, result
        if name == "save_memory_hometown" or body.get("p_action") == "request_v1":
            self.finish_art()
        return 200, [] if result is None else [{"payload":result}]

    def handle(self, request):
        method, path = request["method"], request["path"]
        data = base64.b64decode(request.get("body") or "", validate=True)
        if method == "GET" and path == "/auth/v1/settings":
            return 200, dict(external={"email":True})
        if method == "POST" and path == "/auth/v1/token?grant_type=password":
            if json.loads(data) != {"email":EMAIL, "password":"dummy"}:
                return 400, {}
            self.active = True
            return 200, dict(access_token=TOKEN, expires_in=3600, user=self.user)
        if not self.active or request.get("authorization") != "Bearer " + TOKEN:
            return 401, {}
        if method == "GET" and path == "/auth/v1/user":
            return 200, self.user
        if method == "POST" and path == "/auth/v1/logout?scope=local":
            self.active = False
            return 204, b""
        if path.startswith(OBJECT):
            return self.storage(method, path.removeprefix(OBJECT), data)
        if method == "POST" and path.startswith(RPC):
            return self.endpoint(path.removeprefix(RPC), json.loads(data or b"{}"))
        return 404, {}


def main():
    if not os.getenv("WRITTEN_PGLITE"):
        raise SystemExit("Set WRITTEN_PGLITE to the PGlite dist/index.js path.")
    phone = Phone()
    try:
        with patch("socket.socket.connect", side_effect=AssertionError("live network")):
            phone.setUp()
            for line in sys.stdin:
                status, reply = phone.handle(json.loads(line))
                data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
                print(json.dumps(dict(status=status, body=base64.b64encode(data).decode())), flush=True)
    finally:
        phone.doCleanups()


if __name__ == "__main__":
    main()
