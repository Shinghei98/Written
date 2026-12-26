"""Portable city stamp checks with public bundled artwork and scripted OCR/provider responses."""
from contextlib import nullcontext
from importlib.util import find_spec
from io import BytesIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

import origin_art as art
import origin_art_worker as worker

if find_spec("PIL"):
    from PIL import Image, ImageCms, PngImagePlugin
    import finish_origin_art as portable


def tsv(*words, left=20):
    lines = ["\t".join(portable.TSV_HEADER)]
    for i, word in enumerate(words):
        lines.append(f"5\t1\t1\t1\t{i+1}\t1\t{left}\t{50*i}\t100\t45\t95\t{word}")
    return SimpleNamespace(stdout="\n".join(lines).encode())


@skipUnless(find_spec("PIL"), "Install the owner-images extra")
class OriginFinishing(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.directory / "source.png"
        self.library = art.Editions()
        self.reference = self.library.reference
        self.place = art.Place("Hong Kong", "HK")
        with Image.open(self.reference) as reference:
            self.panel = reference.crop(portable.PRINT)
        self.panel.save(self.source)
        self.enterContext(patch.dict(os.environ, WRITTEN_ORIGIN_FINISHER="portable"))
        self.enterContext(patch.object(worker, "HTTPSConnection", side_effect=AssertionError("offline only")))
        self.engine = self.enterContext(patch.object(portable.shutil, "which", return_value=None))
        self.command = self.enterContext(patch.object(portable.subprocess, "run",
                                                      side_effect=AssertionError("unexpected subprocess")))

    def finish(self, reviewed=True):
        return art.finish(self.source, self.place, self.reference, reviewed=reviewed)

    def test_all_offline_editions_roundtrip_pixel_for_pixel_on_linux(self):
        del os.environ["WRITTEN_ORIGIN_FINISHER"]
        self.enterContext(patch.object(art, "sys", SimpleNamespace(platform="linux")))
        for row in self.library.rows:
            with self.subTest(edition=row["asset"]):
                self.place = art.Place(row["city"], row["country"])
                _, bundled = self.library.lookup(self.place)
                with Image.open(BytesIO(bundled)) as original:
                    original.crop(portable.PRINT).save(self.source)
                    data = self.finish()
                    self.assertEqual(art.checked_png(data), data)
                    with Image.open(BytesIO(data)) as finished:
                        self.assertEqual(finished.size, (384, 576))
                        self.assertEqual(finished.mode, "RGBA")
                        self.assertTrue(finished.tobytes() == original.tobytes())
        self.command.assert_not_called()

    def test_source_size_profile_and_metadata(self):
        full = self.panel.resize((1024, 1536))
        info = PngImagePlugin.PngInfo()
        info.add_text("comment", "must never appear in the stamp")
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        full.save(self.source, pnginfo=info, icc_profile=profile)
        with Image.open(BytesIO(self.finish())) as result:
            self.assertNotIn("comment", result.info)
            self.assertNotIn("icc_profile", result.info)
            self.assertEqual(result.getbbox(), portable.PAPER)
            self.assertEqual(result.crop(portable.PRINT).getchannel("A").getextrema(), (255, 255))

    def test_reject_corrupt_oversize_animated_rotated_and_non_png(self):
        data = self.source.read_bytes()
        chunk = data.index(b"IDAT")
        for bad in (b"invalid", data[:-6], data + b"trailing", data[:chunk+6]+b"bad"+data[chunk+9:]):
            self.source.write_bytes(bad)
            with self.assertRaisesRegex(art.ArtError, "^invalid-png$"):
                self.finish()
        exif = Image.Exif()
        exif[274] = 6
        for image, options in [
                (self.panel, dict(exif=exif)),
                (self.panel, dict(save_all=True, append_images=[self.panel.rotate(180)])),
                (self.panel, dict(icc_profile=b"invalid")),
                (self.panel.convert("RGB"), dict(format="JPEG")),
                (Image.new("RGB", (341, 530)), {}),
                (Image.new("RGB", (342, 4097)), {})]:
            image.save(self.source, **options)
            with self.assertRaisesRegex(art.ArtError, "^invalid-png$"):
                self.finish()
        with patch.object(portable, "MAX_BYTES", len(data)-1):
            self.panel.save(self.source)
            with self.assertRaisesRegex(art.ArtError, "^invalid-png$"):
                self.finish()

    def test_ink_and_geometry_checks_apply_even_on_reviewed_art(self):
        blank = self.panel.copy()
        blank.paste((2, 48, 64), (0, 345, 342, 530))
        border = self.panel.copy()
        border.paste("white", (0, 0, 3, 530))
        for name, image in [("label-missing", blank), ("border-in-print", border),
                            ("palette-mismatch", Image.new("RGB", self.panel.size, "#002943")),
                            ("wrong-proportions", self.panel.resize((530, 530)))]:
            image.save(self.source)
            with self.assertRaisesRegex(art.ArtError, f"^{name}$"):
                self.finish()
        with self.assertRaisesRegex(art.ArtError, "^transparent-print$"):
            art.finish(self.reference, self.place, self.reference, reviewed=True)
        with self.assertRaisesRegex(art.ArtError, "^invalid-reference$"):
            art.finish(self.reference, self.place, self.source, reviewed=True)

    def test_exact_blind_ocr_and_no_review_override_of_a_failure(self):
        with self.assertRaisesRegex(art.ArtError, "^ocr-unavailable$"):
            self.finish(reviewed=False)
        self.engine.return_value = "/fn/tesseract"
        self.command.side_effect = None
        for place, lines in [(self.place, ("Hong", "Kong")), (art.Place("São Luís", "BR"), ("SAO LUIS",)),
                             (art.Place("仙台市", "JP"), ("仙台市",))]:
            self.command.return_value = tsv(*lines)
            art.finish(self.source, place, self.reference)
            arguments, kwargs = self.command.call_args
            self.assertNotIn(place.city.upper(), " ".join(arguments[0]))
            self.assertEqual(kwargs["env"], {"OMP_THREAD_LIMIT": "1"})
            self.assertTrue(kwargs["input"].startswith(b"\x89PNG"))
        for code, reading in [
                ("label-mismatch", tsv("HONG")), ("label-mismatch", tsv("HONG KONG 2")),
                ("label-missing", tsv("HONG KONG", left=100)), ("label-missing", tsv()),
                ("ocr-failed", SimpleNamespace(stdout=b"malformed")), ("ocr-failed", tsv("X", left=-1))]:
            self.command.return_value = reading
            with self.assertRaisesRegex(art.ArtError, f"^{code}$"):
                self.finish()
        for error in [FileNotFoundError(), subprocess.TimeoutExpired("tesseract", 1),
                      subprocess.CalledProcessError(1, "tesseract")]:
            self.command.side_effect = error
            with self.assertRaisesRegex(art.ArtError, "^ocr-failed$"):
                self.finish()

    def test_uncached_city_uses_the_real_finisher_and_requires_independent_review(self):
        place = art.Place("Changzhou", "CN")
        landmark, expected = self.library.lookup(place)
        del self.library.prints[place.key]  # Exercise discovery and delivery instead of the cache.
        with Image.open(BytesIO(expected)) as original:
            original.crop(portable.PRINT).save(self.source)
        artist = worker.Illustrator("unused")
        artist.discover = Mock(return_value=(landmark, "A pagoda reflected in the water."))
        artist.illustrate = Mock(return_value=self.source.read_bytes())
        audit = dict(reference_title="HONG KONG", issues=[], landmark_matches=True,
                     same_series=True, clean_print=True)
        artist._read = Mock(side_effect=[dict(audit, title="CHANGZHOU"), dict(audit, title="WRONG")])
        job = ("ticket", place.city, place.country, art.STYLE)
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [job] + [(True,)] * 4 + [job] + [(True,)] * 3

        def connect():
            return nullcontext(db)

        self.assertTrue(worker.process_one(connect, self.library, artist))
        ticket, name, data = db.execute.call_args.args[1]
        self.assertEqual((ticket, name), (job[0], landmark))
        with Image.open(BytesIO(data)) as result, Image.open(BytesIO(expected)) as proof:
            self.assertTrue(result.tobytes() == proof.tobytes())
        with self.assertRaisesRegex(art.ArtError, "print-review-failed"):
            worker.process_one(connect, self.library, artist)
        self.assertIn("fail_origin_art", db.execute.call_args.args[0])
        self.assertEqual(sum("origin_ticket_current" in c.args[0] for c in db.execute.call_args_list), 6)
        self.assertEqual(sum("finish_origin_art" in c.args[0] for c in db.execute.call_args_list), 1)

    def test_platform_default_and_unknown_backend(self):
        del os.environ["WRITTEN_ORIGIN_FINISHER"]
        self.enterContext(patch.object(art, "sys", SimpleNamespace(platform="darwin")))
        self.command.side_effect = None
        self.command.return_value = SimpleNamespace(returncode=1, stderr=b"other-error")
        with self.assertRaisesRegex(art.ArtError, "print-validation-failed"):
            self.finish()
        self.assertEqual(self.command.call_args.args[0][0], "/usr/bin/swift")
        os.environ["WRITTEN_ORIGIN_FINISHER"] = "unknown"
        with self.assertRaisesRegex(art.ArtError, "invalid-print-finisher"):
            self.finish()
