"""Exercise the exact Fargate client commands without network access."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from aws.campus.joint import client
from aws.campus.profile import test_replay_client as prior


def image(size):
    data = BytesIO()
    Image.new("RGBA", size, (20, 30, 50, 255)).save(data, "PNG")
    return base64.b64encode(data.getvalue()).decode()


class Hosted(prior.Hosted):
    def __init__(self, login):
        super().__init__(login)
        self.available = self.ready = False
        self.city = self.pet = None
        self.scope = "2" * 64
        self.changes = self.requests = 0
        self.drift = False
        self.city_leak = False

    def handle(self, method, path, data, headers):
        if not path.startswith(client.ROOT):
            assert not path.startswith("/rest/v1/rpc/")
            return super().handle(method, path, data, headers)
        assert method == "POST" and headers["apikey"] == self.cfg["key"]
        role = headers["Authorization"].split(".")[0]
        assert role in ("Bearer owner", "Bearer other")
        owner = role == "Bearer owner"
        name = path.removeprefix(client.ROOT)
        args = json.loads(data)
        if name == "profile_request":
            self.requests += owner
            return super().handle(method, prior.client.RPC + "request", data, headers)
        if name == "profile_review":
            assert args == {"p_import": self.cfg["import_id"]}
            if not owner:
                return self.denial
            return 200, dict(self.review, **(self.city or {}), ready=self.ready)
        if name == "save_memory_hometown":
            assert owner
            self.changes += 1
            place, country = args["p_city"], args["p_country"]
            assert (place, country) in [("St. Louis","US"), ("Hong Kong","HK"), (None,None)]
            if self.drift:
                self.review["items"][0]["receipt"] = uuid4().hex
            self.city = dict(originCity=place, originCountry=country, originSource="user",
                             originArt=None, originLandmark=None) if place else None
            return 200, [{"payload":dict(city=place,country=country,source="user" if place else "cleared")}]
        assert args["p_import_id"] == self.cfg["import_id"]
        if name == "personality_origin_art":
            return 200, [{"payload":self.city}] if self.city and (owner or self.city_leak) else []
        assert name == "pet_sticker"
        if not owner or not self.available:
            return 200, []
        if args["p_action"] != "status":
            assert args["p_scope"] == self.scope
            if args["p_action"] == "remove":
                self.pet = dict(state="removed", scope=self.scope)
            elif args["p_action"] == "request_v1" and not self.pet:
                self.pet = dict(state="pending", scope=self.scope)
        return 200, [dict(payload=self.pet or dict(state="available",scope=self.scope))]

    def complete(self):
        self.pet.update(png=image((512,512)), basis="description", state="ready")
        self.city.update(originArt=image((384,576)), originLandmark="synthetic")


class JointClient(TestCase):
    def setUp(self):
        self.login = dict(key="sb_publishable_fixture", owner=prior.identity(),
                          other=prior.identity(), import_id=str(uuid4()))
        self.api = Hosted(self.login)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("live network")))
        self.enterContext(patch("http.client.HTTPSConnection", self.api.connect))

    def invoke(self, action, ok=True, city="St. Louis"):
        code = client.embedded_command(action, city)
        self.assertLessEqual(len(code), 7400)
        with patch.dict(os.environ, {"WRITTEN_TEST_LOGIN":json.dumps(self.login)}, clear=True), \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err, \
                self.assertRaises(SystemExit) as result:
            exec(code, {})
        self.assertEqual(err.getvalue(), "")
        text = out.getvalue()
        for secret in [self.login["key"], self.login["import_id"], "fixture.token", self.api.scope,
                       self.api.review["items"][0]["receipt"], "playing chess",
                       *self.login["owner"].values(), *self.login["other"].values()]:
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, code)
        report = json.loads(text)
        self.assertEqual(result.exception.code, int(not ok), report)
        self.assertEqual(report["status"], "ok" if ok else "failed")
        return report

    def test_same_user_import_to_stickers_and_cleanup(self):
        submit = self.invoke("submit")
        self.assertTrue(submit["noPriorArt"] and submit["accepted"] and submit["storageIsolated"])
        self.assertEqual(self.api.uploads[self.login["owner"]["id"] + "/" + "0"*32 + ".jpg"], client.photo())
        self.api.ready = self.api.available = True
        first = self.invoke("artwork")
        self.assertTrue(first["petRequested"] and first["citySaved"] and first["scopeIsolated"])
        self.api.complete()
        result = self.invoke("verify")
        self.assertEqual(first["claimReceiptSHA256"], result["claimReceiptSHA256"])
        self.assertEqual(result["petSHA256"], sha256(base64.b64decode(self.api.pet["png"])).hexdigest())
        self.assertEqual(result["citySHA256"], sha256(base64.b64decode(self.api.city["originArt"])).hexdigest())
        self.assertTrue(result["sameReport"] and result["stable"] and result["accountIsolated"])
        self.assertEqual((self.api.changes,self.api.requests),(1,3))
        removed = self.invoke("cleanup")
        self.assertTrue(removed["petRemoved"] and removed["cityCleared"])
        self.assertEqual(self.api.uploads,{})
        self.assertEqual(self.api.logouts, {"owner":4,"other":3})

    def test_stale_receipt_does_not_grant_pet(self):
        self.api.ready = self.api.available = self.api.drift = True
        self.assertEqual(self.invoke("artwork", False)["step"],"save-city")
        self.assertIsNone(self.api.pet)

    def test_owner_without_review_or_online_worker_cannot_order(self):
        self.assertEqual(self.invoke("artwork", False)["step"],"review")
        self.api.ready = True
        self.assertEqual(self.invoke("artwork", False)["step"],"pet-state")
        self.assertEqual(self.api.changes,0)
        self.assertIsNone(self.api.pet)

    def test_wrong_account_never_obtains_notebook(self):
        self.api.ready = self.api.available = True
        self.api.denial = (200,self.api.review)
        self.assertEqual(self.invoke("artwork", False)["step"],"isolation")
        self.assertIsNone(self.api.pet)
        self.api.denial = (200,dict(ready=False, items=[]))
        self.invoke("artwork")
        self.api.complete()
        self.api.city_leak = True
        self.assertEqual(self.invoke("verify", False)["step"],"isolation")

    def test_invalid_artwork_fails_closed(self):
        self.api.ready = self.api.available = True
        self.invoke("artwork")
        self.api.complete()
        self.api.pet["png"] = image((384,576))
        self.assertEqual(self.invoke("verify", False)["step"],"pet")
        self.api.city["originArt"] = "not-a-png"
        self.assertEqual(self.invoke("verify", False)["step"],"city")

    def test_action_and_location_are_pinned(self):
        for action, city in [("other","St. Louis"), ("submit","Chicago")]:
            with self.assertRaises(ValueError):
                client.embedded_command(action, city)
