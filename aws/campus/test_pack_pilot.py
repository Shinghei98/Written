"""Check both release contexts before giving them to a Linux builder."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import pack_pilot
import stage


class PilotBundles(unittest.TestCase):
    def test_combined_archive_is_exactly_the_two_reviewed_contexts(self):
        artifacts = pack_pilot.packages()
        self.assertEqual(artifacts, pack_pilot.packages())
        expected = {}
        for lane in ("profile", "stickers"):
            with ZipFile(BytesIO(artifacts[lane + ".zip"])) as worker:
                self.assertIsNone(worker.testzip())
                self.assertEqual(len(worker.namelist()), len(set(worker.namelist())))
                for name in worker.namelist():
                    self.assertFalse(Path(name).is_absolute() or ".." in Path(name).parts)
                    self.assertEqual(worker.read(name), (stage.ROOT / name).read_bytes())
                    expected[lane + "/" + name] = worker.read(name)
        with ZipFile(BytesIO(artifacts["source.zip"])) as combined:
            self.assertEqual(sorted(combined.namelist()), sorted(expected))
            for name, contents in expected.items():
                self.assertEqual(combined.read(name), contents)
        self.assertIn("profile/aws/campus/profile/Dockerfile", expected)
        self.assertIn("stickers/aws/stickers/Dockerfile", expected)
        self.assertNotIn("stickers/aws/campus/inference/Dockerfile", expected)
        self.assertNotIn("stickers/tools/sol_wire.py", expected)

    def test_sticker_manifest_and_immutable_base_are_required(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name, data in pack_pilot.packages().items():
                if name != "source.zip":
                    with ZipFile(BytesIO(data)) as worker:
                        worker.extractall(root)
            recipe = root / pack_pilot.STICKERS
            lines = recipe.read_text().splitlines()
            recipe.write_text("\n".join("FROM python:latest" if s.startswith("FROM ") else s for s in lines))
            with self.assertRaisesRegex(ValueError, "Unpinned stickers"):
                pack_pilot.packages(root)
            ignore = root / (pack_pilot.STICKERS + ".dockerignore")
            ignore.write_text(ignore.read_text() + "\n!**\n")
            with self.assertRaisesRegex(ValueError, "dockerignore"):
                pack_pilot.packages(root)

    def test_ocr_build_and_final_stage_must_both_be_pinned(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name, data in pack_pilot.packages().items():
                if name != "source.zip":
                    with ZipFile(BytesIO(data)) as worker:
                        worker.extractall(root)
            recipe = root / "aws/campus/profile/Dockerfile"
            original = recipe.read_text()
            for line in original.splitlines():
                if line.startswith("FROM "):
                    recipe.write_text(original.replace(line + "\n", "FROM python:latest\n"))
                    with self.subTest(stage=line), self.assertRaisesRegex(ValueError, "Unpinned profile"):
                        pack_pilot.packages(root)
            recipe.write_text(original + "\n  From python:latest AS extra\n")
            with self.assertRaisesRegex(ValueError, "Unpinned profile"):
                pack_pilot.packages(root)


if __name__ == "__main__":
    unittest.main()
