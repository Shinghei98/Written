"""Run the exact profile replay client source against an offline hosted-API double."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

# A sibling dispatcher also has a replay.py. Import this exact source.
_spec = spec_from_file_location("replay_client", Path(__file__).parent / "replay" / "client.py")
client = module_from_spec(_spec)
_spec.loader.exec_module(client)


def identity():
    return dict(email=f"profile-{uuid4().hex}@example.com", pw=uuid4().hex, id=str(uuid4()))


class Hosted:
    def __init__(self, cfg):
        self.cfg = cfg
        self.uploads, self.calls = {}, []
        self.logouts = Counter()
        self.review = dict(ready=True, items=[dict(label="playing chess", receipt=uuid4().hex)])
        self.denial = (200, dict(ready=False, items=[]))
        self.leak, self.stale, self.deny_request = False, False, False

    def handle(self, method, path, data, headers):
        self.calls.append((method, path))
        assert headers["apikey"] == self.cfg["key"]
        if path == "/auth/v1/token?grant_type=password":
            for role in ("owner", "other"):
                user = self.cfg[role]
                if json.loads(data) == dict(email=user["email"],password=user["pw"]):
                    return 200, dict(user=dict(id=user["id"]),access_token=role+".fixture.token")
            raise AssertionError("wrong login")
        role = headers["Authorization"].removeprefix("Bearer ").split(".")[0]
        user = self.cfg[role]
        if path == "/auth/v1/user":
            return 200, dict(id=str(uuid4()) if self.stale and role=="other" else user["id"],email=user["email"])
        if path == "/auth/v1/logout?scope=local":
            self.logouts[role] += 1
            return 204, b""
        if path == client.RPC+"request":
            assert json.loads(data) == {"p_import":self.cfg["import_id"]}
            if role == "other":
                return 200, False
            return (400, {"details":self.cfg}) if self.deny_request else (200, True)
        if path == client.RPC+"review":
            assert json.loads(data) == {"p_import":self.cfg["import_id"]}
            return (200, self.review) if role == "owner" else self.denial
        if method == "POST":
            assert role == "owner" and path.startswith("/storage/v1/object/library-photos/")
            key = path.removeprefix("/storage/v1/object/library-photos/")
            assert key not in self.uploads and "x-upsert" not in headers
            self.uploads[key] = data
            return 200, {"Key":key}
        if method == "GET":
            key = path.removeprefix("/storage/v1/object/authenticated/library-photos/")
            if key in self.uploads and (role == "owner" or self.leak):
                return 200, self.uploads[key]
            return 400, dict(statusCode="404")
        if method == "DELETE":
            assert role == "owner" and path == "/storage/v1/object/library-photos"
            for key in json.loads(data)["prefixes"]:
                self.uploads.pop(key, None)
            return 200, []
        raise AssertionError("unknown operation")

    def connect(self, host, timeout):
        assert host == "cijwovvfnudkphjhlvxs.supabase.co" and 0 < timeout <= 20
        api = self
        class Connection:
            def request(self, *args):
                self.status, body = api.handle(*args)
                self.body = body if isinstance(body,bytes) else json.dumps(body).encode()

            def getresponse(self):
                return self

            def read(self, n):
                return self.body[:n]

            def close(self):
                pass
        return Connection()


class Client(TestCase):
    def setUp(self):
        self.login = dict(key="sb_publishable_fixture", owner=identity(), other=identity(), import_id=str(uuid4()))
        self.api = Hosted(self.login)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.enterContext(patch("http.client.HTTPSConnection", self.api.connect))

    def invoke(self, mode, ok=True, **override):
        command = client.embedded_command(mode)
        self.assertLessEqual(len(command),7400)
        env = dict(WRITTEN_TEST_LOGIN=json.dumps(dict(self.login, **override)))
        with patch.dict(os.environ, env, clear=True), redirect_stdout(StringIO()) as out, \
                redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as result:
            exec(command,{})
        self.assertEqual(err.getvalue(),"")
        text = out.getvalue()
        for secret in [self.login["key"],self.login["import_id"],"fixture.token","playing chess",
                       *self.login["owner"].values(),*self.login["other"].values()]:
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, command)
        report = json.loads(text)
        self.assertEqual(result.exception.code, int(not ok), report)
        self.assertEqual(report["status"],"ok" if ok else "failed")
        return report

    def test_submit_review_and_cleanup_are_independent(self):
        report = self.invoke("submit")
        self.assertTrue(report["accepted"] and report["storageIsolated"])
        owner = self.login["owner"]["id"]
        marker = json.dumps(dict(build="77",owner_id=owner,purpose="private_profile_evaluation",
                                 schema="written-internal-import-v1"),sort_keys=True,separators=(",",":")).encode()
        self.assertEqual(self.api.uploads[owner+"/internal-import.json"],marker)
        photo = self.api.uploads[owner+"/"+"0"*32+".jpg"]
        self.assertEqual(sha256(photo).digest(),sha256(client.photo()).digest())
        with Image.open(BytesIO(photo)) as image:
            self.assertEqual((image.format,image.mode,image.size),("JPEG","RGB",(256,256)))
        self.assertEqual(self.api.logouts, {"owner":1,"other":1})
        report = self.invoke("verify")
        self.assertTrue(report["matched"] and report["reviewIsolated"] and report["stable"])
        self.assertEqual(self.api.calls.count(("POST",client.RPC+"request")),2)
        self.assertEqual(self.api.calls.count(("POST",client.RPC+"review")),3)
        self.assertEqual(len(self.api.uploads),2)
        unrelated = {owner+"/another.jpg":b"keep",self.login["other"]["id"]+"/internal-import.json":b"keep"}
        self.api.uploads.update(unrelated)
        self.assertEqual(self.invoke("cleanup")["absent"],2)
        self.assertEqual(self.api.uploads, unrelated)
        self.assertEqual(self.api.logouts,{"owner":3,"other":2})

    def test_embedded_submit_pins_the_sql_seed_jpeg_even_without_remote_encoder(self):
        jpeg = client.photo()
        command = client.embedded_command("submit")
        with patch.dict(os.environ, WRITTEN_TEST_LOGIN=json.dumps(self.login), clear=True), \
                patch.object(Image, "open", side_effect=AssertionError("unexpected re-encoding")), \
                redirect_stdout(StringIO()), self.assertRaises(SystemExit) as result:
            exec(command,{})
        self.assertEqual(result.exception.code,0)
        self.assertEqual(self.api.uploads[self.login["owner"]["id"] + "/" + "0"*32 + ".jpg"],jpeg)

    def test_request_recovers_after_failed_rpc_without_another_upload(self):
        self.api.deny_request = True
        report = self.invoke("submit",False)
        self.assertEqual((report["step"],report["httpStatus"]),("request",400))
        self.api.deny_request = False
        self.assertTrue(self.invoke("request")["accepted"])
        self.assertEqual(sum(m=="POST" and p.startswith("/storage/") for m,p in self.api.calls),2)
        self.assertEqual(self.api.logouts, {"owner":2, "other":2})

    def test_bad_identities_and_service_credentials_are_refused_before_login(self):
        for changes in [dict(owner=dict(identity(),email="bad@example.org")),dict(other=self.login["owner"]),
                        dict(key="sb_secret_private"), dict(url="wrong"), dict(import_id="invalid")]:
            self.invoke("submit", False, **changes)
        self.assertEqual(self.api.calls,[])
        self.api.stale = True
        self.invoke("submit",False)
        self.assertEqual(self.api.logouts,{"owner":1,"other":1})
        self.assertEqual(self.api.uploads,{})

    def test_other_cannot_read_storage_or_profile(self):
        self.api.leak = True
        self.assertEqual(self.invoke("submit", False)["step"], "isolation")
        self.assertNotIn(("POST",client.RPC+"request"), self.api.calls)
        for bad in [(403,{}),(400,{}),(200,None),(500,{}),(401,{}),(200,self.api.review),(200,dict(ready=False,items=[],leak=True))]:
            self.api.denial = bad
            self.assertEqual(self.invoke("verify", False)["step"],"isolation")
        self.assertEqual(self.api.logouts,{"owner":8,"other":8})

    def test_no_stale_or_unready_claim_can_pass_review(self):
        for bad in [dict(ready=False,items=[]),dict(ready=True,items=[dict(label="wrong")]),
                    dict(ready=True,items=[],unavailable=True)]:
            self.api.review = bad
            self.assertEqual(self.invoke("verify",False)["step"],"review")
        self.assertNotIn(("POST",client.RPC+"request"),self.api.calls)
        self.assertEqual(self.api.logouts,{"owner":3,"other":3})
