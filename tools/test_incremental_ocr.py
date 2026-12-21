"""Offline synthetic tests for owner-scoped photo recognition."""
from contextlib import redirect_stdout
from hashlib import sha256
import hmac
from importlib.util import find_spec
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID

import incremental_ocr as ocr
import prepare_internal_recall as prep
from written_ontology.sol_recall import sha, source_index


OWNER = "11111111-1111-1111-1111-111111111111"
DAY = "2025-03-04T10:00:00Z"


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@unittest.skipUnless(find_spec("PIL"), "Install the owner-images extra")
class IncrementalOCR(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.photos, self.cache = self.base/"photos", self.base/"cache"
        self.photos.mkdir()
        self.rows = []
        self.run_number = 0
        for i, kind in enumerate(["saved", "screenshot", "captured"]):
            name = f"{i:032x}.jpg"
            Image.new("RGB", (24, 18), "red" if i < 2 else "blue").save(self.photos/name)
            self.rows.append(dict(file=name, kind=kind, created=DAY, favourite=bool(i),
                                  city=f"City {i}", ocr=["Imported"], caption="Previous guess"))
        self.raw = {r["file"]: (self.photos/r["file"]).read_bytes() for r in self.rows}
        (self.base/"key").write_bytes(b"synthetic-key-for-test")
        self.engine = self.enterContext(patch.object(ocr, "_engine", return_value=b"vision-1"))
        self.recognize = self.enterContext(patch.object(prep, "_scan_images", side_effect=self.local))
        self.enterContext(redirect_stdout(StringIO()))

    def local(self, scratch, staged):
        return {r["file"]: ["窯", sha(scratch/"jpg"/r["file"])] for r in staged}

    def stage(self, *, owner=OWNER, missing=(), use_cache=True, records=(), incremental=False):
        self.run_number += 1
        self.run = self.base/f"run-{self.run_number}"
        manifest = write(self.photos/"manifest.json", dict(visibility="visible-only-v1", photos=self.rows))
        files = {name: sha(self.photos/name) for name in self.raw if name not in missing}
        write(self.base/"photo-receipt.json", dict(owner_id=owner, manifest_sha256=sha(manifest),
                                                  files=files, missing=missing))
        sources = {"photos", *(r["source"] for r in records)}
        links = [dict(owner_id=owner, source=s, active=True) for s in sorted(sources)]
        self.opts = dict(
            owner_id=owner, key=self.base/"key", output=self.run, incremental=incremental,
            snapshot=write(self.base/"snapshot.json", dict(owner_id=owner, at=DAY, connections=links,
                                                          records=records)),
            consent=write(self.base/"consent.json", dict(owner_id=owner, schema=prep.IMPORT_SCHEMA,
                          build="77", purpose="private_profile_evaluation")),
            ocr_cache=self.cache if use_cache else None,
        )
        proof = prep.prepare(**self.opts)
        self.index = source_index(self.run)
        self.notes = dict(json.loads((self.run/"vision"/"sheet-01.json").read_bytes()))
        return proof

    def test_identical_bytes_scan_once_preserving_actions_ids_metadata_and_seals(self):
        normal = self.stage(use_cache=False)
        # A cold scan also shares an exact duplicate inside its own packet.
        self.assertEqual(len(self.recognize.call_args.args[1]), 2)
        self.assertEqual(normal["image_review"], dict(uploaded=3, missing=0, ocr_scanned=3))
        self.assertFalse(self.cache.exists())
        self.assertEqual(self.stage(), normal)
        self.assertEqual(len(self.recognize.call_args.args[1]), 2)
        self.assertEqual(self.stage(), normal)
        self.assertEqual(self.recognize.call_count, 2)
        self.assertEqual([c["action"] for c in self.index.values()],
                         ["Saved image", "Screenshot", "Camera capture"])
        self.assertEqual(self.notes["P0001"]["ocr"], self.notes["P0002"]["ocr"])
        self.assertNotIn("Imported", str(self.notes))
        self.assertNotIn("Previous guess", str(self.notes))
        self.rows[1]["city"] = "Updated city"
        self.rows.reverse()
        self.stage()
        self.assertEqual(self.notes["P0002"]["metadata"]["city"], "Updated city")
        for code, note in self.notes.items():
            self.assertEqual(note["ocr"], ["窯", self.index[code]["image_sha256"]])
            self.assertEqual(sha(self.run/"vision"/note["image"]), note["ocr"][1])
        self.assertEqual(self.recognize.call_count, 2)

    def test_partial_receipt_then_new_and_changed_jpeg(self):
        last = self.rows[-1]["file"]
        (self.photos/last).unlink()
        self.assertEqual(self.stage(missing=[last])["image_review"], dict(uploaded=2, missing=1, ocr_scanned=2))
        (self.photos/last).write_bytes(self.raw[last])
        self.stage()
        from PIL import Image
        Image.new("RGB", (24, 18), "green").save(self.photos/last)
        self.stage()
        self.assertEqual([len(c.args[1]) for c in self.recognize.call_args_list], [1, 1, 1])
        (self.photos/last).write_bytes(self.raw[last])
        with self.assertRaisesRegex(ValueError, "verified export"):
            prep.prepare(**dict(self.opts, output=self.base/"tampered"))
        self.assertEqual(self.recognize.call_count, 3)

    def test_screening_are_sealed_with_the_personality_proof(self):
        game = dict(owner_id=OWNER, source="steam", action="Game in library", context="Ceramics workshop")
        report = dict(owner_id=OWNER, source="chatgpt", item_id="current", data_type="personality_v4",
                      detail=json.dumps(["e01", None, None, None, "ai_report", "Title\nEnjoys clay."]),
                      extra=dict(provider="chatgpt", format="ai_report_v1", import_id=str(UUID(int=2))))
        proof = self.stage(records=[report, game, game, game], incremental=True)
        self.assertNotIn("prewarm", proof)
        self.assertEqual(proof["projected_duplicate_count"], 2)
        self.assertEqual(proof["screening"]["received"], 5)
        self.assertEqual(proof["screening"]["retained"], 5)
        binding = proof.pop("chatgpt_binding")
        scoped = hmac.digest(self.opts["key"].read_bytes(), UUID(OWNER).bytes, "sha256")
        self.assertEqual(binding, hmac.new(scoped, prep._json(proof).encode(), sha256).hexdigest())

    def test_blank_text_is_a_hit_but_missing_results_are_retried(self):
        self.recognize.side_effect = lambda _, rows: {rows[0]["file"]: []}
        self.assertEqual(self.stage()["image_review"]["ocr_scanned"], 2)
        self.assertEqual(self.notes["P0002"]["ocr"], [])
        self.assertIsNone(self.notes["P0003"]["ocr"])
        self.assertEqual(self.stage()["image_review"]["ocr_scanned"], 3)
        self.assertEqual(len(self.recognize.call_args.args[1]), 1)
        self.stage()
        self.assertEqual(self.recognize.call_count, 2)

    def test_changes_to_owner_key_and_engine_force_new_scans(self):
        self.stage()
        other = "22222222-2222-2222-2222-222222222222"
        self.stage(owner=other)
        (self.base/"key").write_bytes(b"rotated-synthetic-key")
        self.stage(owner=other)
        self.engine.return_value = b"vision-2"
        self.stage(owner=other)
        self.assertEqual([len(c.args[1]) for c in self.recognize.call_args_list], [2]*4)

    def test_interrupted_cache_write_cannot_leave_a_partial_result(self):
        def fail(path, data):
            path.write_bytes(b"partial")
            raise OSError("interrupted")

        with patch.object(ocr, "document", fail):
            proof = self.stage()
        self.assertFalse(list(self.cache.iterdir()))
        self.assertEqual(self.stage(), proof)
        self.assertEqual(self.recognize.call_count, 2)

    def test_packets_share_verified_entries_across_batches_and_final_scan(self):
        scratch = self.base/"stream"/"work"
        (scratch/"jpg").mkdir(parents=True)
        for name, body in self.raw.items():
            (scratch/"jpg"/name).write_bytes(body)
        cards = [dict(image_sha256=sha(scratch/"jpg"/row["file"])) for row in self.rows]
        key = hmac.digest((self.base/"key").read_bytes(), UUID(OWNER).bytes, "sha256")
        with ocr.packet_reader(scratch, key, self.cache, prep._scan_images) as scan:
            first = scan(self.rows[:1], cards[:1])
            rest = scan(self.rows[1:], cards[1:])
        self.assertEqual(self.engine.call_count, 1)
        self.assertEqual(first[self.rows[0]["file"]], rest[self.rows[1]["file"]])
        self.assertEqual([len(c.args[1]) for c in self.recognize.call_args_list], [1, 1])
        self.stage()
        self.assertEqual(self.recognize.call_count, 2)
        for i, row in enumerate(self.rows, 1):
            self.assertEqual(self.notes[f"P{i:04d}"]["ocr"], {**first, **rest}[row["file"]])

    def test_packets_retry_a_missing_result_but_reuse_successful_blank(self):
        self.recognize.side_effect = lambda _, rows: {rows[0]["file"]: []}
        cards = [dict(image_sha256=sha(self.photos / row["file"])) for row in self.rows]
        with ocr.packet_reader(self.base, b"k"*32, None, prep._scan_images) as scan:
            self.assertEqual(scan(self.rows, cards), {row["file"]: [] for row in self.rows[:2]})
            self.assertEqual(scan(self.rows, cards), {row["file"]: [] for row in self.rows})
            self.assertEqual(len(self.recognize.call_args.args[1]), 1)
            with self.assertRaises(ValueError):
                scan(self.rows * 2, cards * 2)

    def test_invalid_cache_is_a_miss_and_replacement_is_private(self):
        proof = self.stage()
        self.assertEqual(self.cache.stat().st_mode & 0o077, 0)
        first, second = self.cache.iterdir()
        for item in (first, second):
            self.assertEqual(item.stat().st_mode & 0o077, 0)
            item.chmod(0o600)
        write(first, [json.loads(first.read_bytes())[0], ["forged"]])
        second.write_bytes(b"truncated")
        self.assertEqual(self.stage(), proof)
        self.assertEqual(len(self.recognize.call_args.args[1]), 2)
        self.assertEqual(self.stage(), proof)
        self.assertEqual(self.recognize.call_count, 2)
        actual = self.cache.rename(self.base/"actual")
        self.cache.symlink_to(actual)
        self.assertEqual(self.stage(), proof)
        self.assertEqual(self.recognize.call_count, 3)


class VisionBatch(unittest.TestCase):
    def test_eager_stream_compiles_during_transfer_and_closes_on_cancel(self):
        with (TemporaryDirectory() as tmp, patch.object(ocr.sys, "platform", "darwin"),
              patch.object(ocr.shutil, "which", return_value="/test/swift"),
              patch.object(ocr.subprocess, "Popen") as launch):
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                with ocr.packet_reader(Path(tmp), b"k"*32, None, prep._scan_images, eager=True):
                    launch.assert_called_once()
                    launch.return_value.__enter__.return_value.stdin.write.assert_not_called()
                    raise RuntimeError("cancelled")
            launch.return_value.__enter__.return_value.kill.assert_called_once()
            launch.return_value.__exit__.assert_called_once()

    def test_swift_stream_starts_once_and_only_sends_pending_aliases(self):
        rows = [dict(file=f"{i:032x}.jpg", kind="saved", caption="ignore") for i in range(3)]
        cards = [dict(image_sha256=f"{i:064x}") for i in (0, 0, 2)]
        with (TemporaryDirectory() as tmp, patch.object(ocr.sys, "platform", "darwin"),
              patch.object(ocr.shutil, "which", return_value="/test/swift"),
              patch.object(ocr, "select", return_value=([1], [], [])),
              patch.object(ocr.subprocess, "Popen") as launch):
            reader = launch.return_value.__enter__.return_value
            reader.stdin = BytesIO()
            reader.stdout = BytesIO(b"".join(json.dumps([dict(file=rows[i]["file"], text=[str(i)])]).encode()
                                              + b"\n" for i in (0, 2, 0)))
            with ocr.packet_reader(Path(tmp), b"k"*32, None, prep._scan_images) as scan:
                self.assertEqual(scan([], []), {})
                launch.assert_not_called()
                self.assertEqual(scan(rows[:1], cards[:1]), {rows[0]["file"]: ["0"]})
                self.assertEqual(scan(rows[1:], cards[1:]), {rows[1]["file"]: ["0"], rows[2]["file"]: ["2"]})
                launch.assert_called_once()
                self.assertIn("--packet-stream", launch.call_args.args[0])
                packets = [json.loads(line)["photos"] for line in reader.stdin.getvalue().splitlines()]
                self.assertEqual(packets, [[dict(file=rows[i]["file"], kind="saved")] for i in (0, 2)])
                # A delayed response to a previous packet cannot become a new scan.
                with self.assertRaisesRegex(ValueError, "Unexpected local OCR response"):
                    scan(rows[1:2], [dict(image_sha256="3"*64)])
            launch.return_value.__exit__.assert_called_once()

    def test_code_and_toolchain_changes_invalidate_vision(self):
        with (patch.object(ocr.sys, "platform", "darwin"),
              patch.object(ocr.shutil, "which", return_value="/test/swift"),
              patch.object(ocr.subprocess, "check_output", return_value=b"Swift A") as probe,
              patch.object(ocr, "sha", side_effect=lambda p: p.name) as digest):
            original = ocr._engine()
            probe.return_value = b"Swift B"
            self.assertNotEqual(ocr._engine(), original)
            probe.return_value = b"Swift A"
            digest.side_effect = lambda p: "changed" if p.suffix == ".swift" else p.name
            self.assertNotEqual(ocr._engine(), original)

    def test_swift_reads_only_the_subset_requested(self):
        with TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            (scratch/"jpg").mkdir()
            rows = [dict(file=f"{i:032x}.jpg", kind="saved") for i in range(3)]
            manifest = write(scratch/"jpg"/"manifest.json", dict(photos=rows))
            def swift(command, **kwargs):
                self.assertEqual(json.loads(Path(command[-4]).read_bytes())["photos"], rows[1:2])
                write(Path(command[-1]), [dict(file=rows[1]["file"], text=["窯"])])
            with (patch.object(prep.sys, "platform", "darwin"), patch.object(prep.shutil, "which", return_value="swift"),
                  patch.object(prep.subprocess, "run", swift)):
                self.assertEqual(prep._scan_images(scratch, rows[1:2]), {rows[1]["file"]: ["窯"]})
            self.assertEqual(json.loads(manifest.read_bytes())["photos"], rows)
