"""Offline checks for the isolated queue connection. No provider or database needed."""
from base64 import b64decode
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from unittest import TestCase
from unittest.mock import Mock, call, patch
from uuid import uuid4

import origin_art
import origin_art_worker as cities
import sticker_job as job
from sticker_lane import _checks, _pet_replay


def env(lane="pet", mode="fixture"):
    return {"WRITTEN_TEST_HOST": "aws-0-us-east-1.pooler.supabase.com",
            "WRITTEN_TEST_PROJECT": "r"*20, "WRITTEN_TEST_PASSWORD": "disposable",
            "WRITTEN_TEST_LANE": lane, "WRITTEN_TEST_MODE": mode,
            "WRITTEN_TEST_JOB": str(uuid4())}


class PoolerConnection(TestCase):
    def setUp(self):
        self.sleep = self.enterContext(patch.object(job, "sleep"))
        self.enterContext(patch.object(job, "monotonic", return_value=10))
        self.connect = self.enterContext(patch.object(job.psycopg, "connect"))

    def test_one_quiet_period_across_the_entire_job(self):
        timeout = job.psycopg.OperationalError("(EAUTHQUERY) auth_query secret check timed out")
        config = {"sslmode": "verify-full", "password": "disposable"}
        report, connection = {}, object()
        self.connect.side_effect = [timeout, connection, timeout]
        self.assertIs(job._connect(config, report, 700), connection)
        with self.assertRaises(job.psycopg.OperationalError):
            job._connect(config, report, 700)
        self.sleep.assert_called_once_with(125)
        self.assertEqual(self.connect.call_args_list, [call(**config)] * 3)
        self.assertEqual(report, {"connectionError": "pooler-transient", "connectWaitSeconds": 125})

    def test_no_retry_for_credentials_unclassified_errors_or_short_deadline(self):
        errors = job.psycopg.errors
        for exc, deadline, code in [
            (errors.InvalidPassword("circuit breaker"), 700, "credentials"),
            (errors.InvalidAuthorizationSpecification("timeout expired"), 700, "credentials"),
            (job.psycopg.OperationalError("password authentication failed: auth_query"), 700, "credentials"),
            (job.psycopg.OperationalError("bad certificate"), 700, "other"),
            (job.psycopg.OperationalError("temporarily blocked"), 150, "pooler-transient"),
        ]:
            with self.subTest(code=code, error=exc):
                self.connect.reset_mock()
                self.connect.side_effect = exc
                report = {}
                with self.assertRaises(job.psycopg.OperationalError):
                    job._connect({}, report, deadline)
                self.connect.assert_called_once()
                self.sleep.assert_not_called()
                self.assertEqual(report, {"connectionError": code})

    def test_transient_error_after_sql_submission_never_replays_the_statement(self):
        execute = self.connect.return_value.__enter__.return_value.execute
        for step in ("claim", "publish"):
            self.connect.reset_mock()
            failure = job.psycopg.OperationalError("connection timed out")
            claimed = Mock()
            claimed.fetchone.return_value = (uuid4(),)
            execute.side_effect = [failure] if step == "claim" else [claimed, failure]
            with self.subTest(step=step), patch.dict(os.environ, env(), clear=True), \
                    patch.object(job, "run_lane", return_value=b"png") as run:
                report = {}
                with self.assertRaises(job.psycopg.OperationalError):
                    job.execute(report)
                self.assertEqual(report["step"], step)
                self.assertEqual(execute.call_count, 1 if step == "claim" else 2)
                self.assertEqual(run.call_count, int(step == "publish"))
                self.sleep.assert_not_called()


class CityControls(TestCase):
    SOURCE = "569d11c49ed97d19613fa0018046eb3a21e583f958f94b98c722e66aca646536"
    PROOF = "0df2499855edeb0aabae1921d71c114c42425aa12d2408af53c34cc8f5d45a34"

    def setUp(self):
        self.post = self.enterContext(patch.object(cities.Illustrator, "_post"))
        self.finish = self.enterContext(patch.object(origin_art, "finish", return_value=b"proof"))
        self.validate = self.enterContext(patch.object(job.staging_art, "_validate"))

    def test_invalid_source_stops_before_review(self):
        for bad in (None, "not bytes", b"wrong source"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "unexpected-control"):
                job._city_controls(bad, "test", lambda: True, {})
        self.post.assert_not_called()
        self.finish.assert_not_called()

    @staticmethod
    def reply(**overrides):
        checks = dict(title="ST. LOUIS", reference_title="HONG KONG", landmark_matches=True,
                      same_series=True, clean_print=True, issues=[])
        content = [dict(type="output_text", text=json.dumps({**checks, **overrides}))]
        return dict(status="completed", output=[dict(type="message", content=content)])

    def exercise(self, replies, current=lambda: True, proof_hash=PROOF):
        # Synthetic pixels stand in for the two private files. Keep the real review parser and call budget.
        self.post.side_effect = replies
        report = {}
        with patch.object(job, "hashlib") as hashes:
            hashes.sha256.return_value.hexdigest.side_effect = [self.SOURCE, proof_hash]
            job._city_controls(b"source", "test", current, report)
        return report["controls"]

    def test_same_source_rejected_for_wrong_landmark_then_accepted_for_correct_one(self):
        current = Mock(return_value=True)
        result = self.exercise([self.reply(landmark_matches=False), self.reply()], current)
        self.assertTrue(result["wrongLandmarkRejected"] and result["originalAccepted"])
        self.assertEqual(result["finishedSHA256"], self.PROOF)
        self.assertEqual(current.call_count, 2)
        self.assertEqual([c["stage"] for c in result["calls"]], ["review", "review"])
        for request, landmark in zip(self.post.call_args_list, ("Union Station", "Gateway Arch"), strict=True):
            path, payload, _ = request.args
            self.assertEqual(path, "/v1/responses")
            self.assertNotIn("tools", payload)
            parts = payload["input"][0]["content"]
            self.assertIn(landmark, parts[0]["text"])
            self.assertEqual(parts[-1]["image_url"], cities._image(b"source"))
        self.validate.assert_called_once_with("origin", b"proof")

    def test_unrelated_rejection_or_false_acceptance_cannot_pass_negative_control(self):
        for reply, error, reason in [(self.reply(same_series=False), cities.ReviewRejected, "print-review-failed"),
                                     (self.reply(), RuntimeError, "wrong-landmark-accepted")]:
            with self.subTest(reason=reason):
                self.post.reset_mock()
                with self.assertRaisesRegex(error, reason):
                    self.exercise([reply])
                self.post.assert_called_once()
                self.finish.assert_not_called()

    def test_expired_ticket_failed_positive_and_different_output_stop_delivery(self):
        negative = self.reply(issues=["wrong-landmark"])
        with self.assertRaisesRegex(RuntimeError, "control-budget"):
            self.exercise([negative], Mock(side_effect=[True, False]))
        self.post.assert_called_once()
        with self.assertRaises(cities.ReviewRejected):
            self.exercise([negative, self.reply(issues=["watermark"])])
        self.finish.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "different-proof"):
            self.exercise([negative, self.reply()], proof_hash="0" * 64)


class PetRecheck(TestCase):
    def setUp(self):
        credentials = dict(env(mode="live"), WRITTEN_PET_API_KEY="sk-" + "A" * 32,
                           WRITTEN_TEST_CONTROLS="pet-recheck-v1")
        self.enterContext(patch.dict(os.environ, credentials, clear=True))
        db = self.enterContext(patch.object(job, "_connect"))
        self.execute = db.return_value.__enter__.return_value.execute
        self.run = self.enterContext(patch.object(job, "run_lane"))

    def test_missing_or_changed_source_never_renders_or_saves(self):
        for source in (None, b"", b"wrong painting"):
            with self.subTest(source=source), patch.dict(os.environ):
                self.execute.reset_mock()
                token = uuid4()
                self.execute.return_value.fetchone.side_effect = [(token,), (source,)]
                with self.assertRaisesRegex(ValueError, "unexpected-control"):
                    job.execute({})
                self.assertEqual(self.execute.call_count, 2)
                sql, args = self.execute.call_args.args
                self.assertIn("sticker_pet_source", sql)
                self.assertEqual(args[1], token)
                self.run.assert_not_called()

    def test_verified_source_is_required_by_the_renderer(self):
        digest = "bdc1a7b1b22bff7022f70ed1d2c4e4d338b3a5c1435c4ddd73fea4a9d1b9d888"
        self.execute.return_value.fetchone.side_effect = [(uuid4(),), (b"saved",)]
        self.run.side_effect = RuntimeError("stop-before-save")
        with patch.object(job.hashlib, "sha256") as sha:
            sha.return_value.hexdigest.return_value = digest
            with self.assertRaisesRegex(RuntimeError, "stop-before-save"):
                job.execute({})
            sha.assert_called_once_with(b"saved")
        self.assertEqual(self.run.call_args.kwargs, {"saved_pet": b"saved"})

    def test_replay_checks_ticket_and_returns_exact_bytes_without_an_image_request(self):
        verify = Mock()
        path = "/v1/images/generations"
        with patch("pet_artist.HTTPSConnection") as network:
            reply = _pet_replay(b"saved", path, {"n": 1}, verify)
            image, = reply["data"]
            self.assertEqual(b64decode(image["b64_json"], validate=True), b"saved")
            verify.assert_called_once_with()
            for raw, route, n in ((None, path, 1), (b"saved", "/v1/images/edits", 1), (b"saved", path, 2)):
                with self.assertRaisesRegex(RuntimeError, "unexpected-call"):
                    _pet_replay(raw, route, {"n": n}, verify)
            verify.side_effect = RuntimeError("expired")
            with self.assertRaisesRegex(RuntimeError, "expired"):
                _pet_replay(b"saved", path, {"n": 1}, verify)
            network.assert_not_called()


class StickerJob(TestCase):
    def test_controls_reject_fixtures_wrong_lanes_and_unknown_versions(self):
        for lane, mode, version in (("origin", "fixture", "city-v1"), ("pet", "live", "city-v1"),
                                    ("pet", "fixture", "pet-recheck-v1"), ("origin", "live", "pet-recheck-v1"),
                                    ("pet", "live", "pet-recheck-v2"),
                                    ("origin", "live", "unknown")):
            credentials = dict(env(lane, mode), WRITTEN_TEST_CONTROLS=version)
            if mode == "live":
                credentials[f"WRITTEN_{lane.upper()}_API_KEY"] = "sk-" + "A" * 32
            with self.subTest(lane=lane, mode=mode), patch.dict(os.environ, credentials, clear=True), \
                    patch.object(job, "_connect") as database:
                with self.assertRaisesRegex(ValueError, "invalid-controls"):
                    job.execute({})
                database.assert_not_called()

    def test_review_reports_only_allowlisted_booleans(self):
        payload = dict(title="private", clean_print=True, abstract_style="yes", one_pet=False)
        reply = dict(output=[dict(type="message", content=[
            dict(type="output_text", text=json.dumps(payload))])])
        self.assertEqual(_checks(reply, "review"), {"clean_print": True})
        self.assertEqual(_checks(reply, "screen"), {"one_pet": False})
        self.assertEqual(_checks(reply, "discovery"), {})
        self.assertEqual(_checks({"output": [None]}, "review"), {})

    def test_private_preview_before_rejection_does_not_publish(self):
        credentials = dict(env(mode="live"), WRITTEN_PET_API_KEY="sk-" + "A"*32)

        def reject(lane, key, current, report, preview):
            preview(b"synthetic" * 12)
            raise RuntimeError("private review details")

        with patch.dict(os.environ, credentials, clear=True), patch.object(job, "run_lane", reject), \
                patch.object(job.psycopg, "connect") as database, patch.object(job, "signal"), \
                redirect_stdout(StringIO()) as output:
            cursor = database.return_value.__enter__.return_value.execute
            cursor.return_value.fetchone.side_effect = [(uuid4(),), (True,)]
            self.assertEqual(job.main(), 1)
            result = json.loads(output.getvalue())
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["previewBytes"], 108)
            self.assertNotIn("private", output.getvalue())
            self.assertNotIn("synthetic", output.getvalue())
            self.assertIn("sticker_preview", cursor.call_args.args[0])
            self.assertEqual(cursor.call_count, 2)

    def test_single_artist_injected_and_removed(self):
        for lane in ("origin", "pet"):
            credentials = env(lane, "live")
            artist = "WRITTEN_" + lane.upper() + "_API_KEY"
            credentials[artist] = "sk-" + "A"*32
            with patch.dict(os.environ, credentials, clear=True):
                picked, mode, uid, key, config = job.settings()
                self.assertEqual((picked, mode, str(uid), key),
                                 (lane, "live", credentials["WRITTEN_TEST_JOB"], credentials[artist]))
                self.assertEqual(config["sslmode"], "verify-full")
                self.assertEqual(config["user"], "written_sticker_" + lane + "." + "r"*20)
                self.assertEqual(dict(os.environ), {})

    def test_invalid_configuration_never_connects(self):
        for extra in (dict(WRITTEN_TEST_MODE="live"), dict(WRITTEN_TEST_LANE="unknown"),
                      dict(WRITTEN_ORIGIN_API_KEY="wrong"), dict(WRITTEN_PET_API_KEY="unwanted"),
                      dict(OPENAI_API_KEY="shared"), dict(PGSERVICE="wrong"), dict(WRITTEN_TEST_HOST="example.invalid"),
                      dict(WRITTEN_TEST_MODE="live", WRITTEN_PET_API_KEY='{"key":"not plaintext"}')):
            with self.subTest(fields=extra.keys()), patch.dict(os.environ, {**env(), **extra}, clear=True), \
                    patch.object(job.psycopg, "connect") as database:
                with self.assertRaises(ValueError):
                    job.execute({})
                database.assert_not_called()

    def test_duplicate_and_lost_claim_never_render_or_log_details(self):
        for result in (None, False):
            with patch.dict(os.environ, env(), clear=True), patch.object(job, "run_lane") as run, \
                    patch.object(job.psycopg, "connect") as database, patch.object(job, "signal"), \
                    redirect_stdout(StringIO()) as output:
                database.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (result,)
                self.assertEqual(job.main(), 1)
                self.assertEqual(json.loads(output.getvalue())["step"], "claim")
                self.assertNotIn("disposable", output.getvalue())
                run.assert_not_called()

    def test_publication_has_no_retry_on_conflict_or_uncertain_ack(self):
        for reply in (False, OSError("private error from provider")):
            with patch.dict(os.environ, env(), clear=True), patch.object(job, "run_lane", return_value=b"png") as run, \
                    patch.object(job.psycopg, "connect") as database, patch.object(job, "signal"), \
                    redirect_stdout(StringIO()) as output:
                cursor = database.return_value.__enter__.return_value.execute.return_value
                cursor.fetchone.side_effect = [(uuid4(),), (reply,) if reply is False else reply]
                self.assertEqual(job.main(), 1)
                self.assertEqual(json.loads(output.getvalue())["step"], "publish")
                self.assertNotIn("private error", output.getvalue())
                self.assertEqual(database.call_count, 2)
                run.assert_called_once()
