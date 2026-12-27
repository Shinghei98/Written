"""Run without Docker. Check the actual worker context, without the checkout on sys.path."""
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import pack_worker as pack


class WorkerPackaging(unittest.TestCase):
    def extract(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        with ZipFile(BytesIO(pack.source())) as z:
            z.extractall(root)
        return root

    def test_exact_reproducible_context(self):
        source = pack.source()
        root = self.extract()
        for path in (".env", ".aws/credentials", "tools/secret.py", "photos/example.jpg",
                     "aws/campus/profile/test_other.py", "aws/campus/profile/archive.sql"):
            file = root / path
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text("NEVER-ARCHIVE")
        self.assertEqual(source, pack.source(root))
        with ZipFile(BytesIO(source)) as z:
            self.assertEqual(z.namelist(), list(pack.INPUTS))
            self.assertEqual(z.read(pack.IGNORE).decode(), pack.dockerignore())
            self.assertNotIn("NEVER-ARCHIVE", "".join(z.read(n).decode() for n in z.namelist()))
            for file in z.namelist():
                p = Path(file)
                self.assertFalse(p.is_absolute() or ".." in p.parts or p.name.startswith("test_"))
                self.assertNotIn(p.suffix, (".sql", ".jpg", ".png", ".zip"))
                self.assertNotIn(p.name, ("campus_profile.py", "rehearse.py", "pack_worker.py"))
            modules = {Path(name).stem for name in z.namelist() if name.startswith(pack.HERE) and name.endswith(".py")}
            self.assertEqual(modules, set(pack.RUNTIME))

    def test_reject_changed_certificate_symlinks_and_dockerignore(self):
        root = self.extract()
        ca = root / pack.SUPABASE_CA
        original = ca.read_bytes()
        ca.write_bytes(original + b"unexpected extra data")
        with self.assertRaisesRegex(ValueError, "Supabase CA"):
            pack.source(root)
        ca.write_bytes(original)
        ignore = root / pack.IGNORE
        ignore.write_text(pack.dockerignore() + "!**\n")
        with self.assertRaisesRegex(ValueError, "dockerignore"):
            pack.source(root)
        ignore.write_text(pack.dockerignore())
        entry = root / pack.HERE / "profile_worker.py"
        copy = root / "elsewhere.py"
        entry.rename(copy)
        entry.symlink_to(copy)
        with self.assertRaisesRegex(ValueError, "regular repository file"):
            pack.source(root)

    def test_locked_runtime_and_nonroot_build_checks(self):
        root = self.extract()
        recipe = (root / pack.HERE / "Dockerfile").read_text()
        self.assertRegex(recipe, r"(?m)^FROM python:3\.12-slim-trixie@sha256:[0-9a-f]{64} AS runtime-builder$")
        self.assertIn("USER 65534:65534", recipe)
        self.assertIn("RUN --network=none", recipe)
        self.assertIn("prepare_internal_recall._scan_images", recipe)
        self.assertIn("profile_worker.preflight(photos=True)", recipe)
        self.assertIn("stub.assert_no_pending_responses()", recipe)
        self.assertIn('--only-binary=:all: --no-deps', recipe)
        self.assertTrue(recipe.rstrip().endswith(
            'ENTRYPOINT ["python", "-B", "aws/campus/profile/profile_worker.py"]'))
        locked = set()
        for relative in pack.INPUTS:
            if not Path(relative).name.startswith("requirements"):
                continue
            for line in (root / relative).read_text().splitlines():
                if not line or line.startswith("#") or line in {"-r requirements.txt", "-r ../inference/requirements.txt"}:
                    continue
                self.assertRegex(line, r"^[A-Za-z0-9_-]+(?:\[binary\])?==\d+(?:\.\d+)+$")
                locked.add(line.split("==")[0])
        self.assertTrue({"botocore", "Pillow", "psycopg-binary", "jsonschema"} <= locked)

    def test_imports_from_extracted_worker_only(self):
        root = self.extract()
        # Isolated Python ignores the checkout, local configuration and shell PYTHONPATH.
        # Refuse credential discovery or a connection at module import time.
        script = """
from pathlib import Path
import sys
def offline(name, args):
    if name in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen"}:
        raise RuntimeError("unexpected import-time side effect")
sys.addaudithook(offline)
root = Path.cwd().resolve()
sys.path[:0] = [str(root / p) for p in ("aws/campus/profile", "aws/campus/inference", "tools", "semantic/src")]
import bedrock_provider, profile_storage, profile_store, profile_job, profile_worker
import origin_match, personality_worker, refresh_personality_deck, smoke, swipe_receipts
for module in (profile_worker, profile_store, profile_job, profile_storage, bedrock_provider,
               origin_match, personality_worker, swipe_receipts, smoke):
    if not Path(module.__file__).resolve().is_relative_to(root):
        raise RuntimeError("unpackaged worker dependency")
if len(swipe_receipts.IMPLEMENTATION) != 64 or "US" not in origin_match._country_codes():
    raise RuntimeError("receipt or country data unavailable")
"""
        subprocess.run([sys.executable, "-IB", "-c", script], cwd=root, timeout=45, check=True,
                       env={"PATH": os.defpath, "HOME": "/nonexistent"})


if __name__ == "__main__":
    unittest.main()
