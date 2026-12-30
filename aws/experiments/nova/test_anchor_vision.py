"""Synthetic photo adapters. All images are temporary blank swatches."""
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from anchor_reader import ReaderError
import anchor_vision as vision
import sol_anchors


class AnchorVision(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"WRITTEN_OBSERVATION_MODEL": vision.LUNA}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError))
        folder = self.enterContext(TemporaryDirectory())
        self.cards, self.paths, self.scans = [], {}, {}
        for i, color in enumerate(("blue", "red"), 1):
            key = f"source-id-{i}"
            path = Path(folder) / f"private-file-{i}.jpg"
            Image.new("RGB", (8, 8), color).save(path)
            self.paths[key] = path
            self.scans[key] = dict(kind="captured", ocr=[f"tag-{i}"], metadata=dict(city="private place"))
            self.cards.append(dict(id=key, source="photos", action="Camera capture", context="", photo=True,
                                   date="2024-01-10", event=f"event-{i}",
                                   image_sha256=sha256(path.read_bytes()).hexdigest()))
        self.secret = b"s" * 32
        self.approve = Mock(return_value=True)
        self.reply = dict(o=[[2, "A textile loom"], [1, "A clay vase"]])
        self.reader = Mock(return_value=(self.reply, dict(input_tokens=15, output_tokens=8)))

    def observe(self, **overrides):
        options = dict(cards=self.cards, scans=self.scans, paths=self.paths,
                       secret=self.secret, approve=self.approve, reader=self.reader)
        return vision.observe(**(options | overrides))

    def screen(self, rows, allow=True):
        return vision.screened_cards(rows, secret=self.secret, permit=lambda row, field, text: allow)

    def test_luna_sees_ordered_frames_and_ids_bind_the_correct_observations(self):
        rows, receipt, usage = self.observe()
        self.assertEqual(usage["input_tokens"], 15)
        self.reader.assert_called_once()
        (prompt, schema), options = self.reader.call_args
        self.assertEqual(options["model"], vision.LUNA)
        self.assertEqual(set(schema["properties"]), {"o"})
        self.assertEqual(len(options["images"]), 2)
        self.assertTrue(all(not p.exists() for p in options["images"]))
        self.assertIn("tag-1", prompt)
        self.assertNotIn("event-1", prompt)
        self.assertNotIn("private", prompt.partition(vision.sol_wire.MARKER)[2])
        self.assertNotIn("source-id-", prompt)
        self.assertEqual([r["context"] for r in rows.values()], ["A clay vase", "A textile loom"])
        self.assertTrue(all(r["extraction"]["request"] == receipt["request"] for r in rows.values()))
        cards = self.screen(rows)
        self.assertEqual(len({c["event"] for c in cards}), 2)
        packet, _ = sol_anchors.opening(cards)
        self.assertIn("A clay vase", packet)
        for private in ("source-id-", "private place", "tag-1", "2024-01-10", "visual_mac"):
            self.assertNotIn(private, packet)
        self.assertEqual((rows, receipt, {}), self.observe(receipt=receipt, reader=None))
        self.reader.assert_called_once()

    def test_replay_is_bound_to_owner_order_ocr_and_exact_response(self):
        _, saved, _ = self.observe()
        altered = deepcopy(saved)
        altered["response"]["observations"][0]["observation"] = "Painter"
        scans = deepcopy(self.scans)
        scans["source-id-2"]["ocr"] = ["new words"]
        for extra in (dict(secret=b"x" * 32), dict(scans=scans), dict(cards=self.cards[::-1]),
                      dict(receipt=altered), dict(receipt={})):
            with self.assertRaises(ValueError):
                self.observe(**(dict(receipt=saved) | extra))
        self.reader.assert_called_once()

    def test_no_reader_or_approval_means_no_request(self):
        for changes in (dict(approve=lambda: 1), dict(approve=lambda: False), dict(secret=b"short"),
                        dict(reader=None), dict(cards=self.cards*13), dict(paths={})):
            with self.assertRaises(ValueError):
                self.observe(**changes)
        with patch.dict(os.environ, {"WRITTEN_OBSERVATION_MODEL": "gpt-5.6-luna"}), self.assertRaises(ValueError):
            self.observe()
        self.reader.assert_not_called()

    def test_withdrawal_invalidates_fresh_result_and_replay(self):
        _, receipt, _ = self.observe()
        for candidate in (None, receipt):
            with self.assertRaisesRegex(ValueError, "approval"):
                self.observe(receipt=candidate, approve=Mock(side_effect=[True, True, False]))
        self.assertEqual(self.reader.call_count, 2)

    def test_bad_image_or_changed_content_never_transmitted(self):
        paths = dict(zip(self.paths, reversed(list(self.paths.values()))))
        with self.assertRaisesRegex(vision.sol.AnalysisError, "changed-image"):
            self.observe(paths=paths)
        path = next(iter(self.paths.values()))
        path.write_text("not an image")
        with self.assertRaisesRegex(ReaderError, "^invalid-image$"):
            self.observe()
        self.reader.assert_not_called()

    def test_progressive_jpeg_is_allowed_but_metadata_and_trailers_are_not(self):
        path = next(iter(self.paths.values()))
        Image.new("RGB", (8, 8), "yellow").save(path, progressive=True)
        clean = path.read_bytes()
        self.cards[0]["image_sha256"] = sha256(clean).hexdigest()
        self.observe()
        self.reader.reset_mock()
        # Include APP1 both in the header and between progressive scans.
        xmp = b"http://ns.adobe.com/xap/1.0/\0<test>private place</test>"
        marker = b"\xff\xe1" + (len(xmp)+2).to_bytes(2, "big") + xmp
        second = clean.index(b"\xff\xda", clean.index(b"\xff\xda")+2)
        for data in (clean[:2]+marker+clean[2:], clean[:second]+marker+clean[second:],
                     clean+b"extra", clean+b"extra\xff\xd9", clean+clean, b"\xff\xd8\xff"):
            path.write_bytes(data)
            self.cards[0]["image_sha256"] = sha256(data).hexdigest()
            with self.assertRaisesRegex(ReaderError, "^invalid-image$"):
                self.observe()
        self.reader.assert_not_called()

    def test_missing_duplicate_or_unexpected_slots_fail(self):
        for rows in ([[1, "ink"]], [[1, "ink"], [1, "canvas"]], [[1, "ink"], [3, "canvas"]],
                     [[1, "ink"], [2, ""]], [[1, "ink"], [2, "canvas", "hypothesis"]]):
            self.reply["o"] = rows
            with self.assertRaises(ValueError):
                self.observe()

    def test_screening_excludes_unresolved_sensitive_and_unapproved_notes(self):
        self.reply["o"] = [[2, "UNRESOLVED"], [1, "Contact doctor@example.org"]]
        rows, _, _ = self.observe()
        self.assertEqual([], self.screen(rows))
        self.reply["o"][1][1] = "Tennis court"
        rows, _, _ = self.observe()
        self.assertEqual([], self.screen(rows, False))
        self.assertEqual(len(self.screen(rows)), 1)
        rows["source-id-1"]["context"] = "The user plays tennis"
        with self.assertRaisesRegex(ValueError, "changed observation"):
            self.screen(rows)

    def test_duplicate_pixels_across_batches_remain_one_event(self):
        combined = {}
        first = self.cards[0]
        for item in (first, dict(first, id="another", event="second")):
            self.reply["o"] = [[1, "Clay vase"]]
            rows, _, _ = self.observe(cards=[item], scans={item["id"]: self.scans[first["id"]]},
                                      paths={item["id"]: self.paths[first["id"]]})
            combined.update(rows)
        cards = self.screen(combined)
        self.assertEqual(len(cards), 2)
        self.assertEqual(len({c["event"] for c in cards}), 1)


if __name__ == "__main__":
    unittest.main()
