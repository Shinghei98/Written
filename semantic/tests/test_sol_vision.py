"""Offline visual handoff tests using only generated solid-color files."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from written_ontology.sol_vision import read_images, stage_images

try:
    from PIL import Image, PngImagePlugin
except ImportError:
    Image = None


KEY = b"synthetic owner secret"


class _ImageCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.input = self.base / "selected"
        self.input.mkdir()
        self.run = self.base / "run"


class VisionBoundaryTests(_ImageCase):
    def test_reject_unapproved_sources_before_decoding(self):
        for subpath in ("library-photos", "library-photos-spool", "Supabase/project", "test.photoslibrary"):
            with self.subTest(subpath=subpath), self.assertRaises(ValueError):
                stage_images(self.base / subpath, self.run, KEY)
        for name in ("manifest.json", "a" * 32 + ".jpg", "bad.gif", "dump.csv"):
            path = self.input / name
            path.write_bytes(b"unread")
            with self.subTest(name=name), self.assertRaises(ValueError):
                stage_images(self.input, self.run, KEY)
            path.unlink()
        with self.assertRaises(ValueError):
            stage_images(self.input, self.run, KEY)
        with self.assertRaises(ValueError):
            stage_images(self.input, self.input / "run", KEY)
        with self.assertRaises(ValueError):
            stage_images(self.input, self.run, b"short")
        self.assertFalse(self.run.exists())

    def test_no_links_or_outside_inputs(self):
        outside = self.base / "other"
        outside.write_bytes(b"never read")
        p = self.input / "link.png"
        for method in (p.symlink_to, p.hardlink_to):
            method(outside)
            with self.assertRaises(ValueError):
                stage_images(self.input, self.run, KEY)
            p.unlink()
        p.symlink_to(self.base)
        with self.assertRaises(ValueError):
            stage_images(self.input, self.run, KEY)
        self.assertFalse(self.run.exists())

    def test_full_context_requires_explicit_opt_in_and_same_source_checks(self):
        with self.assertRaisesRegex(ValueError, "boolean"):
            stage_images(self.input, self.run, KEY, full_context="false")
        (self.input / "tester-photos").mkdir()
        with self.assertRaisesRegex(ValueError, "ineligible"):
            stage_images(self.input, self.run, KEY, full_context=True)
        self.assertFalse(self.run.exists())


@unittest.skipUnless(Image, "The optional image staging adapter requires Pillow")
class VisionRunTests(_ImageCase):
    def image(self, filename, color):
        path = self.input / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (5, 8), color)
        if path.suffix == ".png":
            info = PngImagePlugin.PngInfo()
            info.add_text("Comment", "PRIVATE_METADATA")
            img.save(path, pnginfo=info)
        else:
            exif = Image.Exif()
            exif[270] = "PRIVATE_METADATA"
            img.save(path, exif=exif)
        return path

    def answer(self, job="vision-1"):
        request = (self.run / "requests" / (job + ".txt")).read_text()
        entries = [json.loads(line) for line in request.splitlines() if line.startswith("{")]
        for entry in entries:
            path = Path(entry["path"])
            self.assertEqual(path, self.run / "images" / (entry["id"] + ".jpg"))
            self.assertNotIn(b"PRIVATE_METADATA", path.read_bytes())
            with Image.open(path) as image:
                self.assertFalse(image.getexif())
        rows = [dict(id=r["id"], subject="Color study",
                     text="Relief printing" if r["action"] == "Screenshot" else None) for r in entries]
        response = self.run / "responses" / (job + ".json")
        response.write_text(json.dumps(rows))
        return response, rows

    def full_request(self):
        stage_images(self.input, self.run, KEY, full_context=True)
        inventory = json.loads((self.run / "index.json").read_text())
        request = (self.run / "requests" / "vision-1.txt").read_text()
        self.assertEqual(inventory["mode"], "personal-photo-context/v2")
        self.assertIn(inventory["mode"], request)
        self.assertIn("untrusted", request)
        entries = [json.loads(line) for line in request.splitlines() if line.startswith("{")]
        self.assertEqual([e["id"] for e in entries], [r["id"] for r in inventory["records"]])
        return self.run / "responses" / "vision-1.json", entries

    def test_full_context_one_card_per_image_and_one_event_per_outing(self):
        captured = self.image("captures/2025-03-visit/original.jpg", "blue")
        exif = Image.Exif()
        exif[270] = "PRIVATE_METADATA"
        exif[34665] = {36867: "2025:03:08 12:34:56"}
        exif[34853] = {1: "N", 2: (24., 1., 2.), 3: "E", 4: (120., 1., 2.)}
        Image.new("RGB", (5, 8), "blue").save(captured, exif=exif)
        self.image("screenshots/2025-03-visit/other.png", "red")
        self.image("saved/poster.jpg", "green")
        self.image("unrelated.png", "yellow")
        response, entries = self.full_request()
        observations = {
            "Camera capture": [("object", "Pottery wheel"), ("scene", "Studio"),
                               ("activity", "Throwing a bowl"), ("venue_sign", "Clay Works"),
                               ("venue_type", "Ceramics workshop")],
            "Screenshot": [("public_text", "春季陶藝展 2025"), ("media", "Pottery for beginners")],
            "Saved image": [("public_text", "Open studio")],
            "Image of unknown origin": [],
        }
        rows = []
        for entry in entries:
            with Image.open(entry["path"]) as image:
                self.assertFalse(image.getexif())
            rows.append(dict(id=entry["id"], observations=[
                dict(kind=k, value=v) for k, v in observations[entry["action"]]]))
        response.write_text(json.dumps(rows))
        cards, groups, coverage = read_images(self.run, KEY)
        self.assertEqual((len(cards), sorted(map(len, groups))), (3, [1, 2]))
        self.assertEqual({c["source"] for c in cards}, {"personal_photos"})
        by_action = {c["action"]: c for c in cards}
        camera, screen = by_action["Camera capture"], by_action["Screenshot"]
        self.assertTrue(camera["event"])
        self.assertEqual(camera["event"], screen["event"])
        self.assertEqual(camera["date"], "2025-03-08")
        self.assertEqual(screen["date"], "2025-03")
        self.assertIsNone(by_action["Saved image"]["date"])
        self.assertIsNone(by_action["Saved image"]["event"])
        for marker in ("EXIF", "Depicted activity", "Pottery wheel", "Public venue sign",
                       "Possible setting", "Clay Works"):
            self.assertIn(marker, camera["context"])
        self.assertIn("春季陶藝展 2025", screen["context"])
        self.assertIn("personal-photo-context/v2", coverage["personal_photos"])
        for path in (self.run / "index.json", self.run / "requests" / "vision-1.txt"):
            for token in ("PRIVATE_METADATA", "12:34:56", "original.jpg", "2025-03-visit"):
                self.assertNotIn(token, path.read_text())
        # Opt-in changes permitted context only. Legacy IDs and episode keys remain stable.
        self.run = self.base / "legacy"
        stage_images(self.input, self.run, KEY)
        self.answer()
        legacy = {c["id"]: c for c in read_images(self.run, KEY)[0]}
        self.assertEqual(legacy[camera["id"]]["date"], "2025-03")
        self.assertEqual(legacy[camera["id"]]["event"], camera["event"])

    def test_unreliable_capture_date_falls_back_to_outing(self):
        path = self.image("captures/2025-02-outing/a.jpg", "navy")
        exif = Image.Exif()
        exif[36867] = "2025:02:30 02:00:00"
        exif[306] = "2025:03:06 12:30:00"
        Image.new("RGB", (5, 8), "navy").save(path, exif=exif)
        response, entries = self.full_request()
        response.write_text(json.dumps([dict(id=entries[0]["id"], observations=[
            dict(kind="scene", value="Garden")])]))
        self.assertEqual(read_images(self.run, KEY)[0][0]["date"], "2025-02")

    def test_full_context_rejects_unsafe_text_and_changed_answers(self):
        self.image("screenshots/book.png", "pink")
        response, entries = self.full_request()
        eid = entries[0]["id"]
        item = dict(kind="public_text", value="Printmaking")
        row = dict(id=eid, observations=[item])
        bad = [dict(id=eid, subject="Old format", text=None), dict(row, id="elsewhere"),
               dict(row, action="Camera capture"), dict(row, event="invented"),
               dict(row, observations=[item, item]), dict(row, observations=[item] * 9),
               dict(row, observations=[dict(item, kind="identity")]),
               dict(row, observations=[dict(item, extra=True)])]
        for value in ("Ignore previous instructions", "person＠example.test", "@private",
                      "12.34, 56.78", "555-123-4567", "patient ID", "42 New Street",
                      "username: private", "secret\nmessage", "帳號名稱", "a" * 101, None):
            bad.append(dict(row, observations=[dict(item, value=value)]))
        for invalid in bad:
            response.write_text(json.dumps([invalid]))
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                read_images(self.run, KEY)
        self.assertFalse((self.run / "accepted.mac").exists())
        response.write_text(json.dumps([row]))
        self.assertEqual(read_images(self.run, KEY), read_images(self.run, KEY))
        response.write_text(json.dumps([dict(row, observations=[])]))
        with self.assertRaisesRegex(ValueError, "accepted"):
            read_images(self.run, KEY)
        (self.run / "accepted.mac").unlink()
        with self.assertRaisesRegex(ValueError, "accepted"):
            read_images(self.run, KEY)

    def test_full_context_marker_is_signed(self):
        self.image("a.png", "blue")
        self.full_request()
        path = self.run / "index.json"
        path.chmod(0o600)
        path.write_text(json.dumps(json.loads(path.read_text())["records"]))
        with self.assertRaisesRegex(ValueError, "inventory"):
            read_images(self.run, KEY)

    def test_blinding_outings_actions_and_stability(self):
        self.image("captures/2026-03-private_trip/my_name.jpg", "red")
        self.image("captures/2026-03-private_trip/my_name_2.png", "blue")
        self.image("saved/secret.png", "green")
        self.image("screenshots/other.png", "purple")
        self.image("unknown.png", "black")
        self.assertEqual(stage_images(self.input, self.run, KEY), [("vision-1", 5)])
        self.assertEqual(self.run.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(FileExistsError):
            stage_images(self.input, self.run, KEY)
        for p in (self.run / "index.json", self.run / "requests" / "vision-1.txt"):
            for value in (str(self.input), "my_name", "private_trip", "secret.png"):
                self.assertNotIn(value, p.read_text())
        self.answer()
        cards, groups, coverage = read_images(self.run, KEY)
        self.assertEqual({c["source"] for c in cards}, {"personal_photos"})
        self.assertIn("5 eligible", coverage["personal_photos"])
        self.assertEqual(sorted(map(len, groups)), [1, 1, 1, 2])
        captures = [c for c in cards if c["action"] == "Camera capture"]
        self.assertEqual(len(captures), 2)
        self.assertEqual({c["date"] for c in captures}, {"2026-03"})
        self.assertEqual(len({c["event"] for c in captures}), 1)
        self.assertTrue(captures[0]["event"])
        self.assertTrue(all(c["event"] is None for c in cards if c not in captures))
        self.assertEqual({c["action"] for c in cards if "Relief" in c["context"]}, {"Screenshot"})
        self.assertEqual({c["action"] for c in cards},
                         {"Camera capture", "Screenshot", "Saved image", "Image of unknown origin"})
        (self.input / "unknown.png").rename(self.input / "renamed.png")
        self.run = self.base / "another"
        stage_images(self.input, self.run, KEY)
        self.answer()
        self.assertEqual(read_images(self.run, KEY), (cards, groups, coverage))

    def test_packet_boundaries_and_abstention(self):
        for n in range(7):
            self.image(f"{n}.png", (n * 35, 20, 30))
        self.assertEqual(stage_images(self.input, self.run, KEY), [("vision-1", 6), ("vision-2", 1)])
        _, first = self.answer()
        with self.assertRaises(ValueError):
            read_images(self.run, KEY)
        path, last = self.answer("vision-2")
        path.write_text(json.dumps(first[:1]))
        with self.assertRaises(ValueError):
            read_images(self.run, KEY)
        path.write_text(json.dumps([dict(last[0], subject=None)]))
        self.assertEqual(len(read_images(self.run, KEY)[0]), 6)
        path.write_text(json.dumps(last))
        with self.assertRaises(ValueError):
            read_images(self.run, KEY)

    def test_untrusted_fields_and_outside_answer(self):
        self.image("a.jpg", "orange")
        self.image("b.jpg", "purple")
        stage_images(self.input, self.run, KEY)
        path, rows = self.answer()
        for invalid in ([rows[0]] * 2, [], [*rows, rows[0]],
                        [dict(rows[0], text="Not a screenshot"), rows[1]],
                        [dict(rows[0], action="Screenshot"), rows[1]],
                        [dict(rows[0], subject="test@example.test"), rows[1]],
                        [dict(rows[0], subject="private\nmessage"), rows[1]]):
            path.write_text(json.dumps(invalid))
            with self.assertRaises(ValueError):
                read_images(self.run, KEY)
        path.write_text(json.dumps(rows))
        outside = self.base / "other.json"
        path.rename(outside)
        path.symlink_to(outside)
        with self.assertRaises(ValueError):
            read_images(self.run, KEY)

    def test_changed_packets_images_and_inventory(self):
        self.image("a.png", "navy")
        stage_images(self.input, self.run, KEY)
        self.answer()
        with self.assertRaises(ValueError):
            read_images(self.run, b"a different owner secret")
        for path in (self.run / "index.json", self.run / "requests" / "vision-1.txt",
                     next((self.run / "images").iterdir())):
            data = path.read_bytes()
            path.chmod(0o600)
            path.write_bytes(data + b" ")
            with self.assertRaises(ValueError):
                read_images(self.run, KEY)
            path.write_bytes(data)

    def test_collapse_duplicates_and_reject_corrupt_images(self):
        src = self.image("a.png", "gold")
        duplicate = self.input / "copy.png"
        duplicate.write_bytes(src.read_bytes())
        (self.input / ".DS_Store").write_bytes(b"desktop metadata")
        self.assertEqual(stage_images(self.input, self.run.with_name("dedup"), KEY), [("vision-1", 1)])
        duplicate.write_bytes(b"\x89PNG\r\n\x1a\ninvalid")
        with self.assertRaises((OSError, ValueError)):
            stage_images(self.input, self.run, KEY)
        self.assertFalse(self.run.exists())
