"""Offline tests for the private art path. Only synthetic pixels and scripted model results."""
import base64
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, PngImagePlugin

import pet_artist as pet


def encoded(image, format="PNG", **kwargs):
    out = BytesIO()
    image.save(out, format=format, **kwargs)
    return out.getvalue()


def decode(url):
    prefix, data = url.split(",", 1)
    assert prefix == "data:image/png;base64"
    return base64.b64decode(data, validate=True)


def reading(**fields):
    content = [dict(type="output_text", text=json.dumps(fields))]
    return dict(status="completed", output=[dict(type="message", content=content)])


def generated(png):
    return dict(data=[dict(b64_json=base64.b64encode(png).decode("ascii"))])


def pointed_ears(*, stray_alpha):
    """One painted shape with an open notch, a white reserve and an isolated mark."""
    image = Image.new("RGBA", (1024, 1024))
    brush = ImageDraw.Draw(image)
    brush.polygon([(112, 112), (418, 310), (606, 310), (912, 112),
                   (868, 625), (660, 912), (365, 912), (156, 625)], (218, 103, 39, 255))
    brush.ellipse((426, 442, 598, 582), (0, 0, 0, 0))
    brush.ellipse((300, 471, 386, 553), (112, 63, 34, 128))
    brush.ellipse((486, 164, 538, 216), (42, 57, 79, stray_alpha))
    return encoded(image)


class PetArtistTests(TestCase):
    def setUp(self):
        self.transport = self.enterContext(patch.object(pet, "HTTPSConnection"))
        self.conn = self.transport.return_value
        self.conn.getresponse.return_value.status = 200
        self.api = pet.PetArtist("private-key")
        self.verify = Mock()
        self.record = "Rabbit · Angora · cream and russet"
        tag = PngImagePlugin.PngInfo()
        tag.add_text("Comment", "private text")
        self.portrait = encoded(Image.new("RGBA", (640, 960), (200, 80, 20, 192)), pnginfo=tag)
        painting = Image.new("RGBA", (1024, 1024))
        ImageDraw.Draw(painting).ellipse((88, 160, 936, 860), fill=(220, 172, 130, 255))
        self.source = dict(visual_facts_only=True, one_pet=True,
                           usable_reference=True, no_people_or_products=True)
        self.approved = dict(likeness=True, clean_cutout=True, watercolor=True,
                             abstract_style=True, readable_at_small_size=True)
        self.painting = generated(encoded(painting, pnginfo=tag))

    def replies(self, *entries):
        self.conn.getresponse.return_value.read.side_effect = [
            json.dumps(entry).encode() for entry in entries]

    def run_job(self):
        return self.api.render(self.record, self.portrait, self.verify)

    def assert_review_views(self, sticker, large, small):
        # The actual object and both review views must derive from the same unchanged finish.
        raw = base64.b64decode(self.painting["data"][0]["b64_json"])
        finished, thumbnail = pet._finish(raw)
        self.assertEqual(sticker, finished)
        for original, view in ((finished, large), (thumbnail, small)):
            with Image.open(BytesIO(original)) as rgba, Image.open(BytesIO(decode(view["image_url"]))) as rgb:
                self.assertEqual(rgb.mode, "RGB")
                self.assertEqual(rgb.size, rgba.size)
                self.assertEqual(rgb.getpixel((0, 0)), (128, 128, 128))
                expected = Image.alpha_composite(Image.new("RGBA", rgba.size, "#808080"), rgba)
                self.assertTrue(rgb.tobytes() == expected.convert("RGB").tobytes())
        self.assertEqual(Image.open(BytesIO(decode(small["image_url"]))).size, (112, 112))

    def test_photo_edit_strips_metadata_validates_output_and_rechecks_lease(self):
        self.replies(reading(**self.source), self.painting, reading(**self.approved))
        calls = []
        self.verify.side_effect = lambda: calls.append("verified")
        self.conn.request.side_effect = lambda method, path, *args, **kwargs: calls.append(path)
        sticker = self.run_job()
        self.assertEqual(calls, ["verified", "/v1/responses", "verified", "/v1/images/edits",
                                 "verified", "/v1/responses"])
        self.assertEqual(self.conn.close.call_count, 3)
        preflight, paint, review = [json.loads(call.args[2]) for call in self.conn.request.call_args_list]
        for body in (preflight, paint, review):
            self.assertIs(body["store"], False)
            self.assertNotIn("tools", body)
            self.assertNotIn("private-key", json.dumps(body))
        reference = paint["images"][0]["image_url"]
        self.assertEqual(reference, preflight["input"][0]["content"][1]["image_url"])
        self.assertNotIn(b"private text", decode(reference))
        self.assertEqual(Image.open(BytesIO(decode(reference))).mode, "RGB")
        self.assertEqual(paint["background"], "transparent")
        self.assertEqual(self.record, json.loads(paint["prompt"].split("Visual record: ")[1]))
        self.assertTrue(review["text"]["format"]["strict"])
        _, large, small, original = review["input"][0]["content"]
        self.assertEqual(reference, original["image_url"])
        self.assert_review_views(sticker, large, small)
        image = Image.open(BytesIO(sticker))
        self.assertEqual((image.size, image.mode), ((512, 512), "RGBA"))
        self.assertLessEqual(len(sticker), 1024 * 1024)
        self.assertNotIn(b"private text", sticker)
        self.assertEqual(image.getpixel((1, 1))[3], 0)
        self.assertEqual(image.getpixel((256, 256)), (220, 172, 130, 255))
        self.assertEqual(image.getpixel((10, 256))[:3], (255, 251, 242))

    def test_orientation_and_hidden_pixels_preserve_only_visible_image(self):
        exif = Image.Exif()
        exif[274], exif[315] = 6, "private"
        photo = encoded(Image.new("RGB", (1200, 600), "white"), "JPEG", exif=exif)
        clean = pet._reference(photo)
        self.assertNotIn(b"private", clean)
        self.assertEqual(Image.open(BytesIO(clean)).size, (512, 1024))
        hidden = encoded(Image.new("RGBA", (128, 128), (123, 234, 111, 0)), "WEBP", lossless=True)
        self.assertEqual(Image.open(BytesIO(pet._reference(hidden))).getpixel((20, 20)), (255, 255, 255))

    def test_description_only_and_portrait_only(self):
        self.replies(reading(**self.source), self.painting, reading(**self.approved),
                     reading(**self.source), self.painting, reading(**self.approved))
        self.api.render("Bird · Male Gouldian finch with black head", None, self.verify)
        first, draw, audit = self.conn.request.call_args_list
        self.assertTrue(json.loads(first.args[2])["input"][0]["content"][0]["text"].startswith(pet._TEXT_ONLY))
        self.assertEqual(len(json.loads(first.args[2])["input"][0]["content"]), 1)
        self.assertEqual(draw.args[1], "/v1/images/generations")
        self.assertNotIn("images", json.loads(draw.args[2]))
        self.assertIn("representative animal", json.loads(draw.args[2])["prompt"])
        self.assertEqual(len(json.loads(audit.args[2])["input"][0]["content"]), 3)
        self.api.render("", self.portrait, self.verify)
        photo_check = json.loads(self.conn.request.call_args_list[-3].args[2])
        self.assertNotIn(pet._TEXT_ONLY, photo_check["input"][0]["content"][0]["text"])
        self.assertEqual(self.conn.request.call_args_list[-2].args[1], "/v1/images/edits")
        for _, draw, review in (self.conn.request.call_args_list[:3], self.conn.request.call_args_list[3:]):
            prompt = json.loads(draw.args[2])["prompt"]
            self.assertIn("abstract watercolor", " ".join(prompt.lower().split()))
            request = json.loads(review.args[2])
            self.assertIn("abstract_style", request["input"][0]["content"][0]["text"])
            schema = request["text"]["format"]["schema"]
            self.assertIn("abstract_style", schema["required"])
            self.assertIn("watercolor", schema["required"])

    def test_likeness_uses_only_the_available_reference(self):
        for portrait in (None, self.portrait):
            with self.subTest(photo=portrait is not None):
                self.conn.reset_mock()
                self.replies(reading(**self.source), self.painting, reading(**self.approved))
                record = "Dog · Irish Setter · red with a white patch on the chest"
                sticker = self.api.render(record, portrait, self.verify)
                self.assertEqual(self.conn.request.call_count, 3)
                check = json.loads(self.conn.request.call_args.args[2])
                spec = check["text"]["format"]
                self.assertEqual(spec["name"], "pet_review")
                self.assertEqual(set(spec["schema"]["required"]), set(self.approved))
                header, full, thumbnail, *source = check["input"][0]["content"]
                brief = header["text"]
                self.assertIn("SAME sticker at two sizes", brief)
                self.assertIn("visible watermarks", brief)
                self.assertIn("invented injuries", brief)
                self.assertNotIn("corgi", brief.lower())
                self.assertEqual(json.loads(brief.split("Visual record: ")[1]), record)
                self.assertIn("uniform mid-gray review surface", brief)
                self.assertIn("backdrops", brief)
                self.assertIn("fine warm-white edge", brief)
                self.assert_review_views(sticker, full, thumbnail)
                if portrait is None:
                    self.assertEqual(source, [])
                    self.assertIn("no source photo", brief)
                    self.assertIn("rusty orange", brief)
                    self.assertIn("predominant coat colors", brief)
                    self.assertIn("markings in their described locations", brief)
                    self.assertNotIn("Image 3", brief)
                    self.assertNotIn(pet._PORTRAIT_LIKENESS, brief)
                else:
                    self.assertEqual(len(source), 1)
                    self.assertIn("Image 3 is the source photo", brief)
                    self.assertIn("pose, gaze", brief)
                    self.assertIn("identifying asymmetries", brief)
                    self.assertIn("correct side", brief)
                    self.assertNotIn(pet._DESCRIPTION_LIKENESS, brief)

    def test_portrait_does_not_suggest_an_injury_or_copy_the_photo_edge(self):
        self.replies(reading(**self.source), self.painting, reading(**self.approved))
        self.api.render(self.record, self.portrait, self.verify)
        paint, review = self.conn.request.call_args_list[-2:]
        prompt = " ".join(json.loads(paint.args[2])["prompt"].lower().split())
        self.assertNotIn("notch", prompt)
        self.assertNotIn("chipped", prompt)
        self.assertIn("one small dark dab", prompt)
        self.assertIn("smooth continuous contour", prompt)
        self.assertIn("visible asymmetries on the correct side", prompt)
        instructions = json.loads(review.args[2])["input"][0]["content"][0]["text"]
        self.assertIn("photo edge or occlusion", instructions)

    def test_style_is_judged_on_the_painted_marks_at_both_scales(self):
        for matched in [False, True]:
            text = pet._review_brief(has_portrait=matched)
            self.assertIn("For abstract_style look at image 2 first", text)
            self.assertIn("Fail detailed naturalistic portraits", text)
            self.assertIn("visible watermarks", text)
            self.assertIn("never score that image as the painting", text)

    def test_description_likeness_failure_never_returns_or_repaints(self):
        self.replies(reading(**self.source), self.painting, reading(**dict(self.approved, likeness=False)))
        with self.assertRaisesRegex(pet.PetArtError, "rejected-sticker"):
            self.api.render(self.record, None, self.verify)
        self.assertEqual([c.args[1] for c in self.conn.request.call_args_list],
                         ["/v1/responses", "/v1/images/generations", "/v1/responses"])

    def test_paper_keeps_white_reserves_and_washes_without_stray_alpha(self):
        finished, thumbnail = pet._finish(pointed_ears(stray_alpha=3))
        for data, size in ((finished, 512), (thumbnail, 112)):
            with self.subTest(size=size), Image.open(BytesIO(data)) as image:
                self.assertEqual(image.size, (size, size))
                self.assertEqual(image.getpixel((size // 2, size // 2)), (255, 251, 242, 255))
                self.assertEqual(image.getpixel((size // 2, size // 8))[3], 0)
                # Even the faintest nonzero alpha belongs to the same piece of paper.
                mask = image.getchannel("A").point(lambda a: 255 if a else 0)
                ImageDraw.floodfill(mask, (size // 2, size // 2), 0)
                self.assertIsNone(mask.getbbox())
        with Image.open(BytesIO(finished)) as image:
            self.assertEqual(image.getpixel((256, 64)), (255, 251, 242, 0))
            # Half-opacity pigment blended into paper can round by one during resizing.
            wash = image.getpixel((153, 256))
            self.assertEqual(wash[3], 255)
            for channel, expected in zip(wash[:3], (183, 157, 138)):
                self.assertAlmostEqual(channel, expected, delta=1)
            self.assertEqual(image.getpixel((256, 131)), (255, 251, 242, 255))

    def test_separate_piece_rejected_before_review_even_when_approval_scripted(self):
        for opacity in (64, 255):
            with self.subTest(opacity=opacity):
                self.conn.reset_mock()
                self.replies(reading(**self.source), generated(pointed_ears(stray_alpha=opacity)),
                             reading(**self.approved))
                with self.assertRaisesRegex(pet.PetArtError, "^unusable-silhouette$"):
                    self.api.render("Dog · Red corgi", None, self.verify)
                self.assertEqual([c.args[1] for c in self.conn.request.call_args_list],
                                 ["/v1/responses", "/v1/images/generations"])

    def test_cutout_diagnostics_require_a_consistent_enum_and_cannot_approve_a_defect(self):
        for clean, issue, error in [(False, "paper_edge", "rejected-sticker"),
                                    (False, "uncertain", "rejected-sticker"),
                                    (False, "none", "invalid-review"),
                                    (True, "clipped_feature", "invalid-review"),
                                    (False, "private text", "invalid-review"),
                                    (False, ["prop"], "invalid-review"),
                                    (True, None, "invalid-review")]:
            with self.subTest(clean=clean, issue=issue):
                self.conn.reset_mock()
                notes = []
                artist = pet.PetArtist("fixture", report_cutout=notes.append)
                verdict = dict(self.approved, clean_cutout=clean)
                if issue is not None:
                    verdict["cutout_issue"] = issue
                self.replies(reading(**self.source), self.painting, reading(**verdict))
                with self.assertRaisesRegex(pet.PetArtError, "^" + error + "$"):
                    artist.render(self.record, None, self.verify)
                self.assertEqual(self.conn.request.call_count, 3)
                screen, _, review = self.conn.request.call_args_list
                self.assertNotIn("cutout_issue", json.loads(screen.args[2])["text"]["format"]["schema"]["required"])
                schema = json.loads(review.args[2])["text"]["format"]["schema"]
                self.assertEqual(set(schema["required"]), set(self.approved) | {"cutout_issue"})
                self.assertEqual(schema["properties"]["cutout_issue"]["enum"], list(pet._CUTOUT_ISSUES))
                self.assertEqual(notes, [issue] if error == "rejected-sticker" else [])

    def test_realistic_watercolor_or_missing_style_verdict_cannot_pass(self):
        # Earlier reviews could approve a faithful watercolor without assessing abstraction.
        legacy = self.approved.copy()
        legacy.pop("abstract_style")
        for photo in (self.portrait, None):
            for verdict, error in [(dict(legacy, abstract_style=False), "rejected-sticker"),
                                   (legacy, "invalid-review")]:
                with self.subTest(portrait=photo is not None, error=error):
                    self.replies(reading(**self.source), self.painting, reading(**verdict))
                    with self.assertRaisesRegex(pet.PetArtError, error):
                        self.api.render(self.record, photo, self.verify)

    def test_local_rejection_before_network(self):
        for text, source in [
                (" ", None), ("猫" * 161, None), ("https://example.org/pet", self.portrait),
                ("Pet\x00fish", None), ("mail@example.org", None), ("Pet", b""),
                ("Pet", b"x" * (8 * 1024 * 1024 + 1)), ("Pet", b"not an image"),
                ("Pet", encoded(Image.new("RGB", (63, 256)))),
                ("Pet", encoded(Image.new("RGB", (8200, 128)))),
                ("Pet", encoded(Image.new("RGB", (128, 128)), "GIF")),
                ("Pet", encoded(Image.new("RGB", (128, 128)), save_all=True,
                                append_images=[Image.new("RGB", (128, 128), "green")]))]:
            with self.assertRaises(pet.PetReferenceError):
                self.api.render(text, source, self.verify)
        self.transport.assert_not_called()

    def test_human_product_ambiguous_or_insufficient_reference_never_generates(self):
        for i, key in enumerate(self.source, 1):
            self.replies(reading(**{**self.source, key: False}))
            with self.assertRaises(pet.PetReferenceError):
                self.run_job()
            self.assertEqual(self.conn.request.call_count, i)
        self.assertTrue(all(c.args[1] == "/v1/responses" for c in self.conn.request.call_args_list))

    def test_every_paid_stage_checks_fresh_permission(self):
        for allowed in range(3):
            self.conn.reset_mock()
            self.replies(reading(**self.source), self.painting, reading(**self.approved))
            self.verify.side_effect = [None] * allowed + [PermissionError()]
            with self.assertRaises(PermissionError):
                self.run_job()
            self.assertEqual(self.conn.request.call_count, allowed)

    def test_malformed_or_ambiguous_model_responses_fail_closed(self):
        duplicate = reading(**self.source)
        duplicate["output"] *= 2
        for bad in [None, {}, {"status": "incomplete"}, duplicate, reading(usable_reference=True),
                    reading(**dict(self.source, one_pet="yes")), reading(**dict(self.source, extra=True))]:
            self.replies(bad)
            with self.assertRaises(pet.PetArtError):
                self.run_job()
        for bad in [generated(b"bad"), dict(data=[]), dict(data=[dict(b64_json="!@#$")])]:
            self.replies(reading(**self.source), bad)
            with self.assertRaises(pet.PetArtError):
                self.run_job()

    def test_wrong_or_unrecognizable_finished_sticker_withheld(self):
        for key in self.approved:
            self.replies(reading(**self.source), self.painting, reading(**{**self.approved, key: False}))
            with self.assertRaisesRegex(pet.PetArtError, "rejected-sticker"):
                self.run_job()

    def test_transparency_dimensions_and_cut_edges(self):
        clipped = Image.new("RGBA", (1024, 1024))
        ImageDraw.Draw(clipped).rectangle((0, 256, 900, 768), fill="black")
        for image in [clipped, Image.new("RGB", (1024, 1024)), Image.new("RGBA", (1024, 1024)),
                      Image.new("RGBA", (1024, 1024), "blue"), Image.new("RGBA", (768, 768))]:
            with self.assertRaises(pet.PetArtError):
                pet._finish(encoded(image))

    def test_network_and_provider_errors_do_not_include_secrets(self):
        self.conn.getresponse.return_value.status = 302
        with self.assertRaisesRegex(pet.PetArtError, "^provider-error$"):
            self.run_job()
        self.conn.request.side_effect = OSError("private text")
        with self.assertRaisesRegex(pet.PetArtError, "^provider-error$"):
            self.run_job()
        self.assertEqual(self.conn.close.call_count, 2)

    def test_size_limit_applies_before_response_decoding(self):
        self.conn.getresponse.return_value.read.side_effect = lambda n: b"x" * n
        with self.assertRaisesRegex(pet.PetArtError, "^oversized-response$"):
            self.run_job()
        self.conn.getresponse.return_value.read.assert_called_once_with(64 * 1024 + 1)

    def test_model_preflight_sends_no_owner_data_or_generation_requests(self):
        self.replies(dict(id=self.api.reader), dict(id=self.api.artist))
        self.api.check_access()
        self.assertEqual([req.args for req in self.conn.request.call_args_list], [
            ("GET", "/v1/models/" + self.api.reader), ("GET", "/v1/models/" + self.api.artist)])
        for req in self.conn.request.call_args_list:
            self.assertEqual(set(req.kwargs), {"headers"})
        self.assertEqual(self.conn.close.call_count, 2)
        self.replies(dict(id="wrong-model"))
        with self.assertRaisesRegex(pet.PetArtError, "^model-unavailable$"):
            self.api.check_access()
        self.conn.getresponse.return_value.status = 401
        with self.assertRaisesRegex(pet.PetArtError, "^model-unavailable$"):
            self.api.check_access()

    def test_reused_artist_never_carries_another_owners_reference_or_facts(self):
        self.replies(reading(**self.source), self.painting, reading(**self.approved),
                     reading(**self.source), self.painting, reading(**self.approved))
        self.run_job()
        self.api.render("Dog · Red and white corgi", None, self.verify)
        photo, description = [json.loads(self.conn.request.call_args_list[i].args[2]) for i in (1, 4)]
        self.assertIn("Angora", photo["prompt"])
        self.assertIn("images", photo)
        self.assertNotIn("images", description)
        self.assertIn("corgi", description["prompt"])
        self.assertNotIn("Angora", description["prompt"])
        for options in [photo, description]:
            self.assertTrue(options["prompt"].startswith(pet._PAINT))
            self.assertNotIn("tabby", options["prompt"].lower())
            self.assertEqual(options["background"], "transparent")
