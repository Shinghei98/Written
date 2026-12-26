"""Offline checks for the staging phone client. PYTHONPATH=tools:aws/campus/dispatch."""
from base64 import b64encode
from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

import phone_test as phone
from pet_reference import select_reference


def picture(width=64, height=64, fmt="JPEG"):
    out = BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", (width, height), "brown").save(out, fmt, compress_level=0)
    return out.getvalue()


class Protocol(TestCase):
    def setUp(self):
        self.uid = {name: str(uuid4()) for name in ("owner", "other")}
        self.source = picture()
        self.env = {"WRITTEN_TEST_PUBLISHABLE_KEY": "sb_publishable_for_tests",
                    "WRITTEN_TEST_IMPORT_ID": str(uuid4())}
        for name in self.uid:
            self.env["WRITTEN_TEST_" + name.upper() + "_EMAIL"] = name + "@example.invalid"
            self.env["WRITTEN_TEST_" + name.upper() + "_PASSWORD"] = "secret-" + name
        out = BytesIO()
        Image.new("RGBA", (512, 512), "brown").save(out, "PNG")
        self.photo = out.getvalue()
        out = BytesIO()
        Image.new("RGBA", (384, 576)).save(out, "PNG")
        self.city = out.getvalue()
        self.report = {}
        self.files = {}
        self.step = "available"
        self.town = None
        self.block = True
        self.basis = "portrait"
        self.actions = []
        self.signed_out = set()
        mock = self.enterContext(patch.object(phone, "HTTPSConnection"))
        mock.return_value.request.side_effect = self.request
        mock.return_value.getresponse.side_effect = lambda: self.response
        self.transport = mock
        self.sleep = self.enterContext(patch.object(phone.time, "sleep"))
        self.cold = False

    def reply(self, data, code=200):
        payload = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.response = SimpleNamespace(status=code, read=lambda n: payload[:n])

    def request(self, method, path, body, headers):
        self.assertEqual(headers["apikey"], self.env["WRITTEN_TEST_PUBLISHABLE_KEY"])
        if path == "/auth/v1/token?grant_type=password":
            auth = json.loads(body)
            account = auth["email"].split("@")[0]
            self.assertEqual(auth["password"], "secret-" + account)
            return self.reply(dict(access_token="session-" + account, user=dict(id=self.uid[account])))
        who = headers["Authorization"].removeprefix("Bearer session-")
        if path == "/auth/v1/user":
            return self.reply(dict(email=who + "@example.invalid", id=self.uid[who]))
        if path == "/auth/v1/logout?scope=local":
            self.signed_out.add(who)
            return self.reply(b"", 204)
        if path.startswith("/storage/v1/object/"):
            if method == "DELETE":
                self.assertEqual(who, "owner")
                for key in json.loads(body)["prefixes"]:
                    del self.files[key]
                return self.reply([])
            key = path.split("/raw-source-archives/")[1]
            self.assertTrue(key.startswith(self.uid["owner"] + "/chewy_orders__"))
            if method == "POST":
                self.assertEqual((who, headers["Content-Type"], headers["x-upsert"]),
                                 ("owner", "application/gzip", "true"))
                self.files[key] = body
                return self.reply({})
            self.assertEqual(method, "GET")
            if who == "other" and self.block or key not in self.files:
                return self.reply(dict(statusCode="404"), 400)
            return self.reply(self.files[key])
        self.assertEqual(headers["Content-Profile"], "public")
        self.assertEqual(headers["Accept-Profile"], "public")
        rpc = path.split("/rest/v1/rpc/written_test_")[1]
        args = json.loads(body)
        if rpc == "import_storage_root":
            self.assertEqual(args["p_expected_owner"], self.uid[who])
            return self.reply(self.uid[who])
        if rpc == "save_memory_hometown":
            self.town = args["p_city"]
            return self.reply([dict(payload=dict(city=self.town, country=args["p_country"],
                                                source="user" if self.town else "cleared"))])
        self.assertEqual(args["p_import_id"], self.env["WRITTEN_TEST_IMPORT_ID"])
        if who == "other":
            return self.reply([])
        if rpc == "personality_origin_art":
            city = dict(originCity=self.town, originSource="user", originCountry="HK",
                        originArt=b64encode(self.city).decode())
            return self.reply([dict(payload=city)] if self.town else [])
        self.assertEqual(rpc, "pet_sticker")
        action = args["p_action"]
        self.actions.append(action)
        if self.cold:
            self.cold = False
            self.assertEqual(action, "status")
            return self.reply([])
        if action != "status":
            self.assertEqual(args["p_scope"], "c" * 64)
            self.step = "pending" if action == "request_v1" else "removed"
        state = dict(state=self.step, scope="c" * 64, basis=None, png=None)
        if self.step == "pending" and action == "status":
            self.step = "ready"
        if state["state"] == "ready":
            state.update(basis=self.basis, png=b64encode(self.photo).decode())
        return self.reply([dict(payload=state)])

    def test_signup_not_needed_auth_storage_and_results_roundtrip(self):
        phone.run(self.report, self.env, self.source)
        self.assertEqual(self.report["status"], "ok")
        self.assertEqual(self.report["petSHA256"], sha256(self.photo).hexdigest())
        self.assertEqual(self.report["citySHA256"], sha256(self.city).hexdigest())
        self.assertEqual(self.report["authenticated"], 2)
        self.assertEqual(self.signed_out, {"owner", "other"})
        self.assertEqual(self.actions.count("request_v1"), 1)
        self.assertFalse(self.files or self.town)
        self.assertEqual(self.step, "removed")
        self.assertTrue(all(c.args[0] == "cijwovvfnudkphjhlvxs.supabase.co"
                            for c in self.transport.call_args_list))
        for secret in [*self.uid.values(), *self.env.values(), "session-other", "session-owner"]:
            self.assertNotIn(secret, json.dumps(self.report))

    def test_unauthorized_read_aborts_before_request_and_erases_staged_data(self):
        self.block = False
        with self.assertRaisesRegex(ValueError, "storage-access"):
            phone.run(self.report, self.env, self.source)
        self.assertFalse(self.files or self.actions)

    def test_cold_dispatcher_polling_never_resubmits_a_grant(self):
        self.cold = True
        phone.run(self.report, self.env, self.source)
        self.assertEqual(self.actions[:3], ["status", "status", "request_v1"])
        self.assertEqual(self.actions.count("request_v1"), 1)
        self.assertTrue(self.sleep.called)

    def test_timeout_withdraws_grant_and_removes_archive(self):
        with patch.object(phone, "WAIT", 0), self.assertRaises(TimeoutError):
            phone.run(self.report, self.env, self.source)
        self.assertFalse(self.files or self.town)
        self.assertEqual(self.step, "removed")
        self.assertEqual(self.signed_out, {"owner", "other"})

    def test_no_description_substitution_and_cleanup_on_failure(self):
        self.basis = "description"
        with self.assertRaisesRegex(ValueError, "photo-not-used"):
            phone.run(self.report, self.env, self.source)
        self.assertFalse(self.files or self.town)
        self.assertEqual(self.step, "removed")
        self.assertEqual(self.signed_out, {"owner", "other"})

    def test_no_pilot_or_privileged_authentication(self):
        for key, value in (("PROJECT", "not-replay"), ("RPC_PREFIX", "foo"), ("PUBLISHABLE_KEY", "sb_secret_abc")):
            with self.subTest(key=key), self.assertRaises((ValueError, IndexError)):
                phone.run({}, {**self.env, "WRITTEN_TEST_" + key: value}, self.source)
            self.transport.assert_not_called()

    def test_identity_guard(self):
        with self.assertRaisesRegex(ValueError, "wrong-owner"):
            phone.run({}, {**self.env, "WRITTEN_TEST_OWNER_ID": self.uid["other"]}, self.source)
        self.assertFalse(self.files or self.actions)

    def test_cli_does_not_print_exception_text(self):
        output = StringIO()
        with patch.object(phone, "run", side_effect=RuntimeError("secret-credential")), redirect_stdout(output):
            self.assertEqual(phone.main(), 1)
        self.assertEqual(json.loads(output.getvalue()), {"status": "failed", "error": "RuntimeError"})

    def test_real_selector_accepts_multichunk_ios_layout(self):
        portrait = picture(640, 640, "PNG")
        self.assertGreater(len(portrait), phone.MIB)
        files = phone.capture(portrait)
        self.assertEqual(len(files), 4)
        manifest = next(reversed(files))
        self.assertTrue(manifest.endswith("__manifest.json.gz"))
        row = dict(item_id="pet-1", name="Milo", creator="Cat", detail="Cat · Domestic Shorthair",
                   color="", source="chewy", manifest=manifest)
        self.assertEqual(select_reference([row], files.__getitem__), ("Cat · Domestic Shorthair", portrait))
        self.assertIsNone(select_reference([dict(row, name="Other")], files.__getitem__))
