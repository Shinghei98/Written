"""Run without Docker. Check the actual worker context, without the checkout on sys.path."""
from io import BytesIO
from hashlib import sha256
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
    def extract(self, *, student=False):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        with ZipFile(BytesIO(pack.student_source() if student else pack.source())) as z:
            z.extractall(root)
        return root

    def test_exact_reproducible_context(self):
        source = pack.source()
        root = self.extract()
        for path in (".env", ".aws/credentials", "tools/secret.py", "photos/example.jpg",
                     "aws/private_sol/handler.py", "aws/private_sol/provision.py",
                     "aws/experiments/nova/profile_project.py", "out/private-sol-release/input.json",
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

    def test_student_only_zip(self):
        root = self.extract(student=True)
        self.assertEqual(set(pack.verify_student(pack.student_source())), set(pack.INPUTS))
        self.assertNotIn("--reveal", (root / "tools/private_storage.py").read_text())
        self.assertNotIn("import data1", (root / "aws/private_sol/discovery_inputs.py").read_text())
        self.assertNotIn("WORK_BY_ALBUM", (root / "tools/music_dictionary.py").read_text())
        self.assertNotIn("synthetic-chess", (root / pack.HERE / "profile_replay.py").read_text())
        self.assertEqual(pack.student_source(), pack.student_source())

    def test_student_runtime_pin_and_final_loader_check_are_isolated(self):
        name = pack.HERE + "Dockerfile"
        original = (self.extract() / name).read_bytes()
        student = (self.extract(student=True) / name).read_bytes()
        self.assertNotIn(b" sid main", original)
        self.assertEqual(student.count(b"debian-security/20261230T000000Z/ trixie-security"), 2)
        self.assertNotIn(b"Check-Valid-Until", student)
        self.assertEqual(student.count(b" sid main"), 1)
        self.assertIn(b"libc6=2.44-7 libc-bin=2.44-7", student)
        self.assertIn(b'test "$before" = "$(other_packages)"', student)
        self.assertNotIn(b"--allow-unauthenticated", student)
        self.assertIn(b'os.confstr("CS_GNU_LIBC_VERSION") == "glibc 2.44"', student)
        self.assertIn(b'LD_BIND_NOW="1"', student)
        probe = student.split(b"COPY <<'PY' /verify.py\n",1)[1].split(b"\nPY\n",1)[0]
        compile(probe, "/verify.py", "exec")
        with self.assertRaisesRegex(ValueError, "Review student runtime"):
            pack._student_dockerfile(original.replace(b"dpkg-deb --extract", b"changed"), b"")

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
        self.assertTrue({"botocore", "Pillow", "psycopg-binary", "jsonschema", "geonamescache"} <= locked)
        self.assertIn("dpkg-deb --extract wamerican_", recipe)
        self.assertIn("engine.local_counter.count(", recipe)
        self.assertIn("ADD --checksum=sha256:", recipe)
        self.assertNotIn("WRITTEN_STUDENT_SOL=", recipe)

    def test_public_counter_settings_match_pinned_vocabulary(self):
        root = self.extract()
        counter = (root / "aws/private_sol/local_counter.py").read_text()
        config = (root / pack.HERE / "o200k_base.json").read_bytes()
        self.assertIn('CONFIG = "' + sha256(config).hexdigest() + '"', counter)
        recipe = (root / pack.HERE / "Dockerfile").read_text()
        vocabulary = re.search(r'VOCABULARY = "([0-9a-f]{64})"', counter)[1]
        self.assertIn("ADD --checksum=sha256:" + vocabulary, recipe)
        self.assertNotIn("out/private-sol-release", recipe)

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
paths, = [line.removeprefix("ENV PYTHONPATH=") for line in
          (root / "aws/campus/profile/Dockerfile").read_text().splitlines() if line.startswith("ENV PYTHONPATH=")]
sys.path[:0] = [str(root / Path(p).relative_to("/app")) for p in paths.split(":")]
import bedrock_provider, profile_storage, profile_store, profile_job, profile_worker
import anchor_review, source_question, nova_profile, nova_provider, prepare_internal_recall, export_internal_recall
import origin_match, personality_worker, refresh_personality_deck, smoke, swipe_receipts
import anchor_reader, anchor_vision, calendar_places, engine, discovery_inputs, vision
import sol_evidence, sol_publication, sol_runtime, sol_student, breadth_plan, direct_claims
from comparative_selection import Revision
from jsonschema import Draft202012Validator
for module in (profile_worker, profile_store, profile_job, profile_storage, bedrock_provider,
               origin_match, personality_worker, swipe_receipts, smoke, anchor_review, source_question, nova_profile,
               anchor_reader, anchor_vision, calendar_places, engine, engine.local_counter, discovery_inputs, vision,
               sol_evidence, sol_publication, sol_runtime, sol_student, breadth_plan, direct_claims,
               nova_provider, prepare_internal_recall, export_internal_recall):
    if not Path(module.__file__).resolve().is_relative_to(root):
        raise RuntimeError("unpackaged worker dependency")
sources = prepare_internal_recall.SUPPORTED
assert len(sources) == 22 and anchor_review.ADDITIONAL_SOURCES == {"health", "location", "twitter"}
anchor_review.check_scope({"pipeline": "campus-us-nova-pro",
                           "rehearsal_policy": "campus-nova-rehearsal-96-v1"}, sources)
assert all(export_internal_recall.record_types(s) for s in sources - {"twitter"})
assert callable(export_internal_recall._x_pages)
if len(swipe_receipts.IMPLEMENTATION) != 64 or "US" not in origin_match._country_codes():
    raise RuntimeError("receipt or country data unavailable")
assert engine.core.SOL == anchor_reader.SOL and engine.core.LUNA == anchor_reader.LUNA
Draft202012Validator.check_schema(direct_claims.schema())
for scoped in (True, False):
    Draft202012Validator.check_schema(breadth_plan.schema(scoped, 3))
# Exercise delayed imports and the full accepted plan, without a provider.
from uuid import uuid4
stage = dict(id="steam", cards=[dict(source="steam", action="Game in library",
             id="row", date=None, event=None, context="Green Stone")])
calls = []
def synthetic(prompt, schema):
    assert prompt.startswith(engine.BREADTH_PREFIX)
    calls.append(1)
    return dict(plan=dict(claims=[], links=[], groups=[], questions=[], note="No check."),
                inventory=dict(claims=[dict(i=1,e=[1],r="interest",v="work focus|@context")],
                               links=[], groups=[]), annotations=[])
cursor = engine.open_stage(stage, [], str(uuid4()), synthetic, lambda:True, comparative=Revision.BREADTH)
assert calls == [1] and not cursor.offers()
assert engine.finish(cursor, [])._state.claims[0]["subject"] == "Green Stone"
"""
        env = {"PATH": os.defpath, "HOME": "/nonexistent"}
        for mode, settings in (
                ("campus-v1", {}),
                ("campus-us-sol-breadth", dict(WRITTEN_STUDENT_SOL="breadth-v1",
                                             WRITTEN_STUDENT_CLAIM_REFS="1",
                                             WRITTEN_PROFILE_STUDENT_SCHEMA="student_private",
                                             WRITTEN_STUDENT_LUNA_WORKERS="4",
                                             WRITTEN_PROFILE_MODE="campus-us-sol-breadth",
                                             AWS_REGION="us-east-1", AWS_EXECUTION_ENV="AWS_ECS_FARGATE"))):
            probe = script + f"\nassert profile_worker.PIPELINE == {mode!r}\n"
            if settings:
                root = self.extract(student=True)
                probe += """
from music_works import split_credits
assert split_credits("One, Jr. & Two、Three") == ["One, Jr.", "Two", "Three"]
import profile_replay
assert profile_replay.PROJECT is None and profile_replay.PILOT is None
assert sol_runtime._luna_workers() == 4
assert sol_student._format() == sol_student.REFS
"""
            subprocess.run([sys.executable, "-IB", "-c", probe], cwd=root, timeout=45, check=True,
                           env={**env, **settings})


if __name__ == "__main__":
    unittest.main()
