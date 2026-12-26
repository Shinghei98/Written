"""Offline worker checks with generated imports, a stub database and no command-line readers."""
from contextlib import redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import campus_profile as profile


class Profile(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Unexpected CLI")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")))
        self.credentials = self.enterContext(patch.object(profile.smoke, "task_credentials"))
        self.post = self.enterContext(patch.object(profile.smoke, "post",
                                                   side_effect=lambda _, body: profile._fixture(body)))
        self.owner, self.current = uuid4(), uuid4()
        self.args = dict(owner_id=self.owner, import_id=self.current, revision="d"*64)

    def test_worker_receipts_match_private_publication_contract(self):
        with redirect_stdout(StringIO()) as logs:
            result = profile.run(**self.args)
        self.assertEqual(logs.getvalue(), "")
        self.credentials.assert_not_called()
        self.post.assert_not_called()
        self.assertEqual(result["summary"], dict(sources=4, observations=6, findings=1, claims=1,
                                                  questions=1, live=False))
        self.assertEqual(result["withheld"], [])
        self.assertNotIn("PrivateName", json.dumps(result))
        claim, = result["claims"]
        question, = result["questions"]
        evidence, = result["question_evidence"]
        proof = question["provenance"]
        profile.swipe_receipts.verify(proof, self.owner, self.current, question["id"], question["question"])
        self.assertEqual(proof["revision"], self.args["revision"])
        self.assertEqual(proof["prediction_sha256"], result["digest"])
        self.assertEqual(result["proof"]["chatgpt_import_id"], str(self.current))
        self.assertEqual(claim["label"], "playing chess")
        self.assertEqual(evidence["receipt"], proof["receipt"])
        self.assertEqual(evidence["evidence"], claim["evidence"])

    def test_two_guarded_requests_use_full_worker_schemas_and_minimized_ledger(self):
        guard = Mock()
        self.assertTrue(profile.run(**self.args, live=True, before_send=guard)["summary"]["live"])
        self.assertEqual(guard.call_count, 2)
        photo, review = [json.loads(call.args[1]) for call in self.post.call_args_list]
        self.assertEqual([photo["model"], review["model"]], [profile.smoke.LUNA, profile.smoke.SOL])
        self.assertEqual([photo["max_output_tokens"], review["max_output_tokens"]], [1024, 4096])
        for request in (photo, review):
            self.assertFalse(request["store"])
            self.assertTrue(request["text"]["format"]["strict"])
            for private in (str(self.owner), str(self.current), "PrivateName", "order-1", "pet-1"):
                self.assertNotIn(private, json.dumps(request))
        self.assertTrue(photo["input"][0]["content"][1]["image_url"].startswith("data:image/jpeg;base64,"))
        message, = review["input"][0]["content"]
        self.assertIn("Black and white checkerboard", message["text"])
        self.assertIn("Folding chess set", message["text"])
        self.assertIn("Dog · Corgi", message["text"])
        packet = profile.sol_wire.prepare(profile.sol_wire.MARKER, profile.direct_claims.schema())
        self.assertEqual(review["text"]["format"]["schema"], packet.schema)

    def test_database_readback_rejects_mutations_and_lost_leases(self):
        rows, links = profile._snapshot(str(self.owner), str(self.current), None)
        db = Mock()
        def read(sql, params):
            self.assertEqual(params[0], self.owner)
            if "public.summary_distilled_records" in sql:
                return Mock(fetchall=lambda: [(r,) for r in sorted(rows, key=lambda r:r["source"])])
            self.assertIn("public.source_connections", sql)
            return Mock(fetchall=lambda: [(r["source"], r["connected_at"], None) for r in links])

        db.execute.side_effect = read
        profile.run(**self.args, db=db)
        with self.assertRaisesRegex(ValueError, "Superseded lease"):
            profile.run(**self.args, live=True, db=db, before_send=lambda:False)
        rows[1]["name"] = "UNEXPECTED"
        with self.assertRaisesRegex(ValueError, "Unexpected staging records"):
            profile.run(**self.args, live=True, db=db)
        self.post.assert_not_called()

    def test_unresolved_photo_cannot_advance_to_sol(self):
        reply = profile.smoke.offline(json.dumps({"model": profile.smoke.LUNA}))
        reply["output"][0]["content"][0]["text"] = json.dumps(dict(o=[[1, "unresolved"]]))
        self.post.side_effect = [reply]
        with self.assertRaisesRegex(ValueError, "checkerboard"):
            profile.run(**self.args, live=True)
        self.assertEqual(self.post.call_count, 1)

    def test_bad_evidence_never_reaches_publication(self):
        def invalid(_, raw):
            result = profile._fixture(raw)
            if json.loads(raw)["model"] == profile.smoke.SOL:
                part = result["output"][0]["content"][0]
                wire = json.loads(part["text"])
                wire["terms"][0]["c"][0]["r"][0][1] = 99
                part["text"] = json.dumps(wire)
            return result
        self.post.side_effect = invalid
        with self.assertRaisesRegex(ValueError, "No grounded findings"):
            profile.run(**self.args, live=True)
        self.assertEqual(self.post.call_count, 2)
