"""Private review transport contracts. Run with python3 -IB aws/private_sol/test_handler.py.

No SDK, network, real environment variables, provider calls or fixtures on disk.
"""
from base64 import b64decode, b64encode
from hashlib import sha256
import importlib.util
from io import BytesIO
import json
from pathlib import Path
from secrets import token_urlsafe
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4


spec = importlib.util.spec_from_file_location("review_handler", Path(__file__).with_name("handler.py"))
handler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handler)


class ClientError(Exception):
    def __init__(self, code):
        self.response = {"ResponseMetadata": {"HTTPStatusCode": code}}


class Objects:
    """S3 writes require the exact current ETag or an explicit create-only guard."""
    def __init__(self):
        self.rows = {}
        self.version = 0
        self.before_write = None
        self.missing_code = 403

    def get_object(self, *, Bucket, Key):
        assert Bucket == "store"
        if Key not in self.rows:
            raise ClientError(self.missing_code)
        body, version = self.rows[Key]
        return {"Body": BytesIO(body), "ETag": version}

    def put_object(self, *, Bucket, Key, Body, ContentType, IfMatch=None, IfNoneMatch=None):
        assert Bucket == "store" and ContentType == "application/json"
        assert (IfMatch is not None) != (IfNoneMatch is not None)
        if self.before_write:
            hook, self.before_write = self.before_write, None
            hook()
        if IfMatch is not None:
            if Key not in self.rows or self.rows[Key][1] != IfMatch:
                raise ClientError(412)
        elif IfNoneMatch != "*" or Key in self.rows:
            raise ClientError(409)
        self.version += 1
        etag = f'"{self.version}"'
        self.rows[Key] = Body, etag
        return {"ETag": etag}


class Reviews(unittest.TestCase):
    def setUp(self):
        self.clock = 1000
        self.objects, self.events = Objects(), []
        self.launch_status = 202
        self.secrets = Mock()
        self.secrets.get_secret_value.return_value = {"SecretString": '["fixture","offline"]'}
        self.model = Mock(side_effect=self.generate)
        self.env = {"BUCKET": "store", "CREDENTIAL": "unavailable"}
        clients = {"s3": self.objects, "lambda": self, "secretsmanager": self.secrets}
        self.enterContext(patch.object(handler, "os", SimpleNamespace(environ=self.env)))
        self.enterContext(patch.object(handler, "time", lambda: self.clock))
        self.enterContext(patch.object(handler, "service", clients.__getitem__))
        self.enterContext(patch.dict(sys.modules, {
            "engine": SimpleNamespace(generate=self.model),
            "botocore.exceptions": SimpleNamespace(ClientError=ClientError),
        }))
        self.token, self.session = self.pair()
        self.ticket = str(uuid4())

    def pair(self):
        token = token_urlsafe(32)
        session = handler.Session(sha256(token.encode()).hexdigest())
        sources = [{"id": "sample", "name": "Example"}, {"id": "combined", "name": "Joint"}]
        packet = dict(stages=sources, simulation=True, expires=self.clock + 3600)
        state = dict(sources=sources, revision=str(uuid4()), manifest=handler.digest(packet),
                     status="available", ticket="", costs=[], decisions=[],
                     simulation=True, expires=packet["expires"])
        session.save("input.json", packet)
        session.save("state.json", state)
        return token, session

    def invoke(self, *, FunctionName, InvocationType, Payload):
        self.assertEqual((FunctionName, InvocationType), ("queue", "Event"))
        if self.launch_status == 202:
            self.events.append(json.loads(Payload))
        return {"StatusCode": self.launch_status}

    def generate(self, packet, decisions, revision, ticket, retrieve, record, authorized):
        self.assertTrue(authorized())
        for i in range(len(decisions)):
            self.assertEqual(retrieve(i), {"stage": i})
        index = len(decisions)
        record(index, {"stage": index})
        # Distinct branch lengths make a partial or overlong commit observable.
        end = dict(yes=0, no=0, skip=0, favourite=0)
        nodes = [dict(id=1, next=dict(end, yes=2, favourite=2)), dict(id=2, next=end)]
        return dict(source=packet["stages"][index]["id"], revision=revision, ticket=ticket,
                    nodes=nodes, root=1), 0.01

    def state(self):
        return self.session.get("state.json")[0]

    def body(self, op, answers=None, **edits):
        state = self.state()
        data = dict(op=op, answers=[] if answers is None else answers, ticket=self.ticket,
                    revision=state["revision"], index=len(state["decisions"]))
        return data | edits

    def api(self, request, *, token=None, code=200, **edits):
        raw = handler.encode(request)
        if edits.get("isBase64Encoded"):
            raw = b64encode(raw)
        event = dict(routeKey="POST /review", body=raw.decode(),
                     headers={"authorization": "Bearer " + (token or self.token)})
        with patch.dict(self.env, clear=True, BUCKET="store", WORKER="queue"):
            result = handler.lambda_handler(event | edits, None)
        self.assertEqual(result["statusCode"], code)
        self.assertEqual(result["headers"]["Cache-Control"], "no-store")
        value = json.loads(result["body"])
        if code != 200:
            self.assertEqual(value, {})
        return value

    def prepare(self):
        result = self.api(self.body("prepare"))
        self.assertEqual(result["status"], "pending")
        self.assertIsNone(result["deck"])
        self.assertEqual(self.events[-1], dict(session=self.session.sid, ticket=self.ticket))
        return self.events[-1]

    def run_job(self, event):
        # Simulate an independent Lambda environment even when a CAS hook
        # starts the worker from inside an in-flight gateway request.
        with patch.dict(self.env, clear=True, BUCKET="store", CREDENTIAL="unavailable"):
            result = handler.lambda_handler(event, None)
            self.assertFalse(any(name.startswith("WRITTEN_PROFILE_") for name in self.env))
            return result

    def ready(self):
        self.assertEqual(self.run_job(self.prepare()), {"status": "ready"})
        value = self.api(self.body("poll"), isBase64Encoded=True)
        self.assertEqual(value["status"], "ready")
        self.assertEqual(json.loads(b64decode(value["deck"])), self.state()["deck"])
        self.assertEqual(set(value), {"sources", "index", "revision", "ticket", "status", "deck"})

    def test_auth_route_and_payload_boundary(self):
        state = self.body("state")
        before = self.objects.version
        for headers in ({}, {"authorization": "Bearer short"},
                        {"authorization": "Basic " + self.token},
                        {"authorization": "Bearer " + self.token + " extra"}):
            self.api(state, headers=headers, code=401)
        for missing in (403, 404):
            self.objects.missing_code = missing
            self.api(state, token=token_urlsafe(32), code=403)
        self.api(state, routeKey="GET /review", code=404)
        self.api(state, body="x" * 4097, code=413)
        self.api(state, body="{", code=409)
        for bad in ({"bootstrap": True}, {"session": self.session.sid, "ticket": self.ticket},
                    state | {"instructions": "unexpected"}, state | {"op": "bootstrap"},
                    state | {"index": False}, state | {"answers": ["yes"]}):
            self.api(bad, code=409)
        self.assertEqual(self.run_job({"bootstrap": True}), {"ignored": True})
        self.assertEqual(self.run_job({"routeKey": "POST /review"}), {"ignored": True})
        self.assertEqual(self.run_job(dict(session="../", ticket=self.ticket)), {"error": "PermissionError"})
        self.assertEqual(before, self.objects.version)
        self.assertFalse(self.events or self.secrets.mock_calls)
        self.model.assert_not_called()

    def test_bearer_selects_only_its_own_session(self):
        other_token, other = self.pair()
        self.ready()
        summary = self.api(self.body("state"), token=other_token)
        self.assertEqual(summary["revision"], other.current()[0]["revision"])
        self.assertIsNone(summary["deck"])
        self.api(self.body("commit", ["no"]), token=other_token, code=409)
        self.api(self.body("disconnect"), token=other_token)
        self.assertEqual(self.state()["status"], "ready")
        self.assertEqual(other.get("state.json")[0], {"status": "closed"})

    def test_all_votes_receipt_replay_and_completion(self):
        for first in (["no"], ["skip"], ["yes", "no"], ["favourite", "yes"]):
            with self.subTest(first=first):
                self.token, self.session = self.pair()
                self.ticket = str(uuid4())
                self.ready()
                commit = self.body("commit", first)
                result = self.api(commit)
                self.assertEqual(result["status"], "available")
                self.assertNotEqual(result["revision"], commit["revision"])
                self.assertIsNone(result["deck"])
                self.assertEqual(self.api(commit), result)
                self.api(commit | {"answers": ["yes", "skip"]}, code=409)
                self.ticket = str(uuid4())
                self.ready()
                self.api(commit, code=409)
                final = self.body("commit", ["yes", "favourite"])
                done = self.api(final)
                self.assertEqual(done["status"], "complete")
                self.assertEqual(self.api(final), done)
                self.assertEqual(self.state()["decisions"], [first, final["answers"]])
                self.assertEqual(self.state()["costs"], [0.01, 0.01])
                self.api(self.body("prepare"), code=409)
        self.assertEqual(self.model.call_count, 8)

    def test_stale_bindings_and_nonterminal_votes_never_commit(self):
        request = self.body("prepare")
        for change in ({"index": -1}, {"revision": str(uuid4())}, {"ticket": "unknown"}):
            self.api(request | change, code=409)
        self.api(self.body("commit", ["skip"]), code=409)
        self.ready()
        before = self.objects.version
        for answers in ([], ["yes"], ["favourite"], ["no", "yes"], ["other"],
                        ["skip"] * 9, "skip", [False], [{}]):
            self.api(self.body("commit", answers), code=409)
        for op in ("prepare", "poll", "commit"):
            body = self.body(op, ["skip"] if op == "commit" else [])
            for bad in ({"index": 1}, {"revision": "stale"}, {"ticket": str(uuid4())}):
                self.api(body | bad, code=409)
        self.assertEqual(self.objects.version, before)
        self.assertEqual(self.state()["decisions"], [])

    def test_delivered_twice_and_launch_failure_do_not_repeat_model_call(self):
        self.launch_status = 500
        self.api(self.body("prepare"), code=503)
        self.assertEqual(self.state()["status"], "pending")
        self.launch_status = 202
        self.api(self.body("poll"))
        self.assertFalse(self.events)
        self.clock += 11
        self.api(self.body("poll"))
        event = self.prepare()
        self.assertEqual(self.events, [event, event])
        self.assertEqual(self.run_job(event | {"ticket": str(uuid4())}), {"skipped": True})
        self.assertEqual(self.run_job(event), {"status": "ready"})
        self.assertEqual(self.run_job(event), {"skipped": True})
        self.assertEqual(self.api(self.body("prepare"))["status"], "ready")
        self.assertEqual(len(self.events), 2)
        self.model.assert_called_once()

    def test_optimistic_lock_selects_one_worker_and_one_commit(self):
        event = self.prepare()
        winner = []
        self.objects.before_write = lambda: winner.append(self.run_job(event))
        self.assertEqual(self.run_job(event), {"error": "ValueError"})
        self.assertEqual(winner, [{"status": "ready"}])
        self.model.assert_called_once()
        self.objects.before_write = lambda: self.api(self.body("commit", ["skip"]))
        self.api(self.body("commit", ["no"]), code=409)
        self.assertEqual(self.state()["decisions"], [["skip"]])

    def test_abstention_accepts_only_empty_commit(self):
        def empty(*args):
            deck, cost = self.generate(*args)
            return deck | {"nodes": [], "root": 0}, cost

        self.model.side_effect = empty
        self.ready()
        self.api(self.body("commit", ["no"]), code=409)
        self.assertEqual(self.api(self.body("commit"))["status"], "available")
        self.assertEqual(self.state()["decisions"], [[]])
        self.model.assert_called_once()

    def test_late_event_cannot_replace_next_deck(self):
        self.ready()
        first = self.events[0]
        self.api(self.body("commit", ["skip"]))
        self.ticket = str(uuid4())
        second = self.prepare()
        version = self.objects.version
        self.assertEqual(self.run_job(first), {"skipped": True})
        self.assertEqual(self.objects.version, version)
        self.assertEqual(self.run_job(second), {"status": "ready"})
        self.assertEqual(self.state()["deck"]["source"], "combined")
        self.assertEqual(self.model.call_count, 2)

    def test_expiration_timeout_and_delayed_work(self):
        event = self.prepare()
        self.clock += 301
        self.assertEqual(self.run_job(event), {"skipped": True})
        self.clock += 300
        self.assertEqual(self.api(self.body("poll"))["status"], "failed")
        self.assertEqual(len(self.events), 1)
        self.clock = self.state()["expires"]
        self.api(self.body("state"), code=403)
        self.assertEqual(self.run_job(event), {"error": "PermissionError"})
        self.model.assert_not_called()

    def test_disconnect_during_generation_cannot_reinstall_deck_or_record(self):
        event = self.prepare()

        def revoke(packet, decisions, revision, ticket, retrieve, record, authorized):
            self.assertTrue(authorized())
            self.api(self.body("disconnect"))
            record(0, {"unexpected": True})
            raise AssertionError("record survived revocation")

        self.model.side_effect = revoke
        self.assertIn("error", self.run_job(event))
        self.assertEqual(self.state(), {"status": "closed"})
        self.assertNotIn(self.session.prefix + "receipt-0.json", self.objects.rows)
        self.api(dict(op="state", index=0, ticket="", revision="", answers=[]), code=403)
        self.assertEqual(self.run_job(event), {"error": "PermissionError"})
        self.model.assert_called_once()

    def test_disconnect_wins_if_ready_races_its_conditional_write(self):
        event = self.prepare()
        self.objects.before_write = lambda: self.run_job(event)
        self.api(self.body("disconnect"))
        self.assertEqual(self.state(), {"status": "closed"})
        self.model.assert_called_once()

    def test_revocation_after_receipt_blocks_final_install(self):
        event = self.prepare()
        disconnect = self.body("disconnect")

        def revoke_before_install(*args):
            result = self.generate(*args)
            self.api(disconnect)
            return result

        self.model.side_effect = revoke_before_install
        self.assertIn("error", self.run_job(event))
        self.assertEqual(self.state(), {"status": "closed"})
        self.assertIn(self.session.prefix + "receipt-0.json", self.objects.rows)
        self.api(disconnect | {"op": "state"}, code=403)
        self.model.assert_called_once()

    def test_tamper_fails_before_secret_or_provider_access(self):
        event = self.prepare()
        packet, version = self.session.get("input.json")
        self.session.save("input.json", packet | {"simulation": False}, version)
        self.assertEqual(self.run_job(event), {"status": "failed"})
        self.assertEqual(self.state()["error"][0], "manifest")
        self.assertFalse(self.secrets.mock_calls)
        self.model.assert_not_called()
        self.assertIsNone(self.api(self.body("poll"))["deck"])

    def test_failure_does_not_leak_or_repeat_inference(self):
        event = self.prepare()
        self.model.side_effect = RuntimeError("sensitive diagnostic")
        self.assertEqual(self.run_job(event), {"status": "failed"})
        self.assertNotIn("sensitive diagnostic", json.dumps(self.state()))
        response = self.api(self.body("poll"))
        self.assertNotIn("error", response)
        self.assertIsNone(response["deck"])
        self.assertEqual(self.run_job(event), {"skipped": True})
        self.model.assert_called_once()

    def test_duplicate_receipt_never_overwritten(self):
        event = self.prepare()
        first = {"stage": "first"}
        self.session.save("receipt-0.json", first)
        self.assertEqual(self.run_job(event), {"status": "failed"})
        self.assertEqual(self.session.get("receipt-0.json")[0], first)
        self.assertNotIn("deck", self.state())


if __name__ == "__main__":
    unittest.main()
