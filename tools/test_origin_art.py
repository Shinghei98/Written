"""Offline artwork tests. Only public illustrations and scripted model replies."""
import base64
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import origin_art as art
import origin_art_worker as worker


def response(result, search=False):
    data = [dict(type="message", content=[dict(type="output_text", text=json.dumps(result))])]
    if search:
        data.insert(0, dict(type="web_search_call", status="completed",
                            action=dict(sources=[dict(url="https://example.org/monument")])))
    return dict(status="completed", output=data)


class Artwork(TestCase):
    def setUp(self):
        self.enterContext(patch.object(worker, "HTTPSConnection", side_effect=AssertionError("offline only")))
        self.library = art.Editions()
        self.ref = self.library.reference.read_bytes()
        self.candidate = self.library.lookup(art.Place("Tokyo", "JP"))[1]
        self.place = art.Place("Mont-Saint-Michel", "FR")
        self.api = worker.Illustrator("unused")
        self.api._post = Mock()
        self.plan = dict(verified=True, landmark="Mont-Saint-Michel Abbey", scene="A stone abbey over tidal flats.")
        self.review = dict(title="MONT SAINT MICHEL", reference_title="HONG KONG", issues=[],
                           landmark_matches=True, same_series=True, clean_print=True)
        self.job = ("ticket", self.place.city, self.place.country, art.STYLE)
        self.db = Mock()
        self.active = False

    @contextmanager
    def connect(self):
        self.assertFalse(self.active)
        self.active = True
        try:
            yield self.db
        finally:
            self.active = False

    def test_cache_miss_requires_sourced_choice_reference_and_independent_check(self):
        self.db.execute.return_value.fetchone.side_effect = [self.job] + [(True,)] * 4
        replies = iter([response(self.plan, search=True),
                        dict(data=[dict(b64_json=base64.b64encode(self.candidate).decode())]),
                        response(self.review)])
        def transport(path, body, timeout):
            self.assertFalse(self.active, "generation must run outside the DB transaction")
            self.assertIs(body["store"], False)
            self.assertNotIn(self.job[0], json.dumps(body))
            return next(replies)
        self.api._post.side_effect = transport
        with patch.object(worker, "finish", return_value=self.ref) as finish:
            self.assertTrue(worker.process_one(self.connect, self.library, self.api))
        discover, render, audit = [call.args for call in self.api._post.call_args_list]
        self.assertEqual(discover[1]["tool_choice"], "required")
        self.assertIn(self.place.city, str(discover[1]["input"]))
        self.assertEqual(render[0], "/v1/images/edits")
        self.assertEqual(render[1]["images"], [dict(image_url=worker._image(self.ref))])
        brief = json.loads(render[1]["prompt"].splitlines()[-1])
        self.assertEqual(brief["label"], self.place.city.upper())
        self.assertEqual(brief["landmark"], self.plan["landmark"])
        context, style, label, candidate = audit[1]["input"][0]["content"]
        self.assertIn("Image A. Style reference", context["text"])
        self.assertEqual(style["image_url"], worker._image(self.ref))
        self.assertIn("Image B. Candidate print", label["text"])
        self.assertEqual(candidate["image_url"], worker._image(self.candidate))
        self.assertIn("watermark", context["text"])
        self.assertIn("Allow variations", context["text"])
        self.assertNotIn("MONT SAINT MICHEL", str(audit[1]["input"]))
        schema = audit[1]["text"]["format"]
        self.assertTrue(schema["strict"])
        self.assertEqual(set(schema["schema"]["required"]), set(self.review))
        self.assertFalse(schema["schema"]["additionalProperties"])
        self.assertIn("watermark", schema["schema"]["properties"]["issues"]["items"]["enum"])
        self.assertTrue(finish.call_args.kwargs["reviewed"])
        self.assertEqual(self.db.execute.call_args.args[1], ("ticket", self.plan["landmark"], self.ref))

    def test_hometown_cleared_after_research_stops_the_paid_render(self):
        self.db.execute.return_value.fetchone.side_effect = [self.job, (True,), (False,)]
        self.api._post.return_value = response(self.plan, search=True)
        with self.assertRaisesRegex(art.ArtError, "no-current-demand"):
            worker.process_one(self.connect, self.library, self.api)
        self.assertEqual(self.api._post.call_count, 1)
        self.assertIn("private.fail_origin_art", self.db.execute.call_args.args[0])

    def test_manifest_is_a_cache_not_a_registry(self):
        for row in self.library.rows:
            place = art.Place(row["city"], row["country"])
            self.db.execute.return_value.fetchone.side_effect = [
                ("ticket", place.city, place.country, art.STYLE), (True,)]
            self.assertTrue(worker.process_one(self.connect, self.library, self.api))
            self.assertEqual(self.db.execute.call_args.args[1][1:], self.library.lookup(place))
            self.assertIsNone(self.library.lookup(art.Place(place.city, "FR" if place.country != "FR" else "CA")))
        self.api._post.assert_not_called()

    def test_no_proof_no_generation(self):
        for reply in (response(self.plan), response(dict(self.plan, verified=False), search=True)):
            self.api._post.return_value = reply
            with self.assertRaises(art.ArtError):
                self.api.render(self.place, self.library.reference)
        self.assertEqual(self.api._post.call_count, 2)

    def test_wrong_landmark_style_and_spelling_are_rejected(self):
        for bad, code in [(dict(title="MONT MICHEL"), "label-mismatch"),
                          (dict(same_series=False), "style-mismatch"),
                          (dict(landmark_matches=False), "landmark-mismatch"),
                          (dict(clean_print=False), "unclean-print"),
                          (dict(title="HONG KONG"), "copied-scene"),
                          (dict(reference_title="  "), "unreadable-label")]:
            self.api._post.return_value = response(dict(self.review, **bad))
            with self.assertRaisesRegex(art.ArtError, "print-review-failed") as exc:
                self.api.verify(self.place, "Abbey", "Stone tower", self.candidate, self.ref)
            self.assertIn(code, exc.exception.reasons)

    def test_copy_rejected_before_model_request(self):
        with self.assertRaises(worker.ReviewRejected) as exc:
            self.api.verify(self.place, "Abbey", "Stone tower", self.ref, self.ref)
        self.assertEqual(exc.exception.reasons, ("copied-scene",))
        self.api._post.assert_not_called()

    def test_any_issue_blocks_even_if_model_flags_are_true(self):
        for issue in worker._ISSUES:
            self.api._post.return_value = response(dict(self.review, issues=[issue]))
            with self.assertRaises(worker.ReviewRejected) as exc:
                self.api.verify(self.place, "Abbey", "Stone tower", self.candidate, self.ref)
            self.assertEqual(exc.exception.reasons, (issue,))

    def test_diagnostics_are_limited_to_known_codes(self):
        for bad in (None, {}, dict(self.review, issues=["private model text"]),
                    dict(self.review, issues="watermark"), dict(self.review, issues=[{}]),
                    dict(self.review, landmark_matches=1), dict(self.review, title=None),
                    dict(self.review, debug="private model text")):
            self.api._post.return_value = response(bad)
            with self.assertRaises(worker.ReviewRejected) as exc:
                self.api.verify(self.place, "Abbey", "Stone tower", self.candidate, self.ref)
            self.assertEqual(exc.exception.reasons, ("invalid-review",))
            self.assertNotIn("private", repr(exc.exception))

    def test_replay_does_not_special_case_approved_city_label(self):
        place = art.Place("St. Louis", "US")
        approved = dict(self.review, title="ST. LOUIS")
        rejected = dict(approved, same_series=False, landmark_matches=False,
                        issues=["wrong-style", "unclear-landmark"])
        self.api._post.side_effect = [response(approved), response(rejected)]
        args = (place, "Gateway Arch", "A steel arch over the riverfront.", self.candidate, self.ref)
        self.api.verify(*args)
        with self.assertRaises(worker.ReviewRejected) as exc:
            self.api.verify(*args)
        self.assertEqual(set(exc.exception.reasons),
                         {"wrong-style", "unclear-landmark", "style-mismatch", "landmark-mismatch"})
        self.assertEqual(self.api._post.call_count, 2)

    def test_expired_lease_rejected_and_failure_released(self):
        api = Mock()
        api.render.return_value = ("Abbey", self.ref)
        self.db.execute.return_value.fetchone.side_effect = [self.job, (False,), self.job, None]
        self.assertFalse(worker.process_one(self.connect, self.library, api))
        api.render.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            worker.process_one(self.connect, self.library, api)
        self.assertIn("private.fail_origin_art", self.db.execute.call_args.args[0])
        self.assertFalse(worker.process_one(self.connect, self.library, api))
        self.assertEqual(api.render.call_count, 2)

    def test_packaging_has_no_city_specific_code(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Resources").mkdir()
            shutil.copy(self.library.manifest, root / "Resources")
            ref = root / "Assets.xcassets" / self.library.reference.parent.name
            shutil.copytree(self.library.reference.parent, ref)
            catalogue = art.Editions(root)
            for place in (self.place, art.Place("仙台市", "JP"), art.Place("São Luís", "BR")):
                with self.assertRaises(art.ArtError):
                    catalogue.package(place, "Test", b"invalid")
                catalogue.package(place, "Test", self.ref)
                self.assertEqual(art.Editions(root).lookup(place), ("Test", self.ref))
                with self.assertRaises(art.ArtError):
                    catalogue.package(place, "Duplicate", self.ref)
        for name in ("", "../Path", "City\nsecret", "A" * 65):
            with self.assertRaises(art.ArtError):
                art.Place(name, "US")
