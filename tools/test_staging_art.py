"""Offline tests for the bounded, synthetic ECS artwork command."""
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

import staging_art as stage
from test_origin_art import response
from test_pet_artist import encoded, generated, reading


class StagingArt(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("os.umask"))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("network")))
        self.enterContext(patch("pet_artist.HTTPSConnection", side_effect=AssertionError("network")))
        self.enterContext(patch("origin_art_worker.HTTPSConnection", side_effect=AssertionError("network")))
        self.enterContext(patch("finish_origin_art.shutil.which", return_value=None))
        self.alarm = self.enterContext(patch("signal.alarm"))

    def run_task(self, task, live=False, success=True):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = stage.main([task, "--live"] if live else [task])
        self.assertEqual(code, 0 if success else 1)
        self.assertFalse(errors.getvalue())
        self.assertNotIn("private", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "ok" if success else "failed")
        self.assertEqual(report["mode"], "live" if live else "offline")
        self.assertEqual(report["task"], task)
        self.assertEqual([c.args for c in self.alarm.call_args_list[-2:]], [(660 if live else 60,), (0,)])
        return report

    def test_default_real_finishers_no_requests_or_persistent_files(self):
        with TemporaryDirectory() as directory, patch("tempfile.tempdir", directory):
            for task, size in (("pet", [512, 512]), ("origin", [384, 576])):
                report = self.run_task(task)
                self.assertEqual(report["calls"], [])
                self.assertEqual(report["size"], size)
                self.assertGreater(report["bytes"], 67)
                self.assertFalse(os.listdir(directory))

    def test_only_designated_secret_allowed_and_only_in_live_mode(self):
        with patch.object(stage, "_live") as render:
            for task, key in stage._KEYS.items():
                for env in ({}, {key: " "}, {key: "private", "WRITTEN_DATABASE_URL": "private"},
                            {key: "private", "SUPABASE_URL": "private"},
                            {k: "private" for k in stage._KEYS.values()}, {"OPENAI_API_KEY": "private"}):
                    with patch.dict(os.environ, env):
                        self.run_task(task, live=True, success=False)
                with patch.dict(os.environ, {key: "private"}):
                    self.run_task(task, success=False)
            render.assert_not_called()

    def test_live_pet_replays_one_screen_render_and_review(self):
        os.environ["WRITTEN_PET_API_KEY"] = "private-key"
        fixture = Image.new("RGBA", (1024, 1024))
        fixture.paste("red", (64, 128, 768, 896))
        screen = reading(visual_facts_only=True, one_pet=True, usable_reference=True, no_people_or_products=True)
        audit = reading(likeness=True, clean_cutout=True, watercolor=True, abstract_style=True,
                        readable_at_small_size=True)
        image = generated(encoded(fixture))
        image["usage"] = dict(input_tokens=12, output_tokens=45, misc="private")
        with patch.object(stage.PetArtist, "_post", side_effect=[screen, image, audit]) as post:
            report = self.run_task("pet", live=True)
        self.assertEqual([item["stage"] for item in report["calls"]], ["screen", "paint", "review"])
        self.assertEqual(report["calls"][1]["input_tokens"], 12)
        self.assertEqual(post.call_count, 3)
        screen, paint, review = [c.args for c in post.call_args_list]
        self.assertEqual(screen[1]["max_output_tokens"], 2048)
        self.assertEqual(paint[0], "/v1/images/generations")
        self.assertEqual(paint[1]["n"], 1)
        self.assertEqual(paint[1]["background"], "transparent")
        self.assertIn("Corgi", paint[1]["prompt"])
        self.assertEqual(len(review[1]["input"][0]["content"]), 3)
        self.assertFalse(review[1]["store"])

    def test_live_origin_replays_one_discovery_render_and_review(self):
        os.environ["WRITTEN_ORIGIN_API_KEY"] = "private-key"
        image = stage.origin_art.Editions().reference
        with Image.open(image) as original:
            panel = encoded(original.crop(stage.portable.PRINT))
        first = response(dict(verified=True, landmark="Gateway Arch", scene="Arch by the river"), search=True)
        final = response(dict(title="ST. LOUIS", reference_title="HONG KONG", issues=[],
                              landmark_matches=True, same_series=True, clean_print=True))
        with patch.object(stage.Illustrator, "_post", side_effect=[first, generated(panel), final]) as post:
            report = self.run_task("origin", live=True)
        self.assertEqual([item["stage"] for item in report["calls"]], ["discovery", "paint", "review"])
        first, paint, final = [c.args for c in post.call_args_list]
        self.assertEqual(first[1]["max_tool_calls"], 2)
        self.assertEqual(first[1]["max_output_tokens"], 2048)
        self.assertEqual(paint[0], "/v1/images/edits")
        self.assertIn("St. Louis", paint[1]["prompt"])
        self.assertTrue(all(c.args[1]["store"] is False for c in post.call_args_list))
        self.assertEqual(len(final[1]["input"][0]["content"]), 4)

    def test_no_retry_or_sensitive_diagnostics_on_failure(self):
        os.environ["WRITTEN_PET_API_KEY"] = "private"
        with patch.object(stage.PetArtist, "_post", side_effect=OSError("private")) as post:
            self.run_task("pet", live=True, success=False)
            post.assert_called_once()
        with patch.object(stage, "_live", return_value=b"invalid"):
            self.run_task("pet", live=True, success=False)

    def test_no_arbitrary_inputs(self):
        for args in ([], ["--live"], ["pet", "--tabby", "private"], ["origin", "--li"],
                     ["pet", "--live", "--live"], ["private"]):
            error = StringIO()
            with redirect_stderr(error):
                self.assertEqual(stage.main(args), 2)
            self.assertNotIn("private", error.getvalue())

    def test_stage_and_request_limits_apply_before_provider_transport(self):
        artist = stage._Pet("private")
        with patch.object(stage.PetArtist, "_post") as post:
            for count in (0, 1, 3):
                artist.calls = [{}] * count
                with self.assertRaises(RuntimeError):
                    artist._post("/v1/images/generations", {"n": 2})
            post.assert_not_called()
