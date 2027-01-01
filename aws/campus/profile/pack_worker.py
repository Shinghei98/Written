"""Assemble the deployment source archive without any AWS or project credentials.

From the repository root, with a new temporary output directory:

  python3.12 -B aws/campus/profile/pack_worker.py --out "$work/worker.zip"
  unzip -q "$work/worker.zip" -d "$work/context"
  docker build --platform linux/amd64 -f "$work/context/aws/campus/profile/Dockerfile" "$work/context"

Use the resulting image digest in the task definition. This tool never pushes it.
"""
import argparse
import ast
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZIP_DEFLATED


# Reuse the audited import/receipt manifest and the packager that rejects
# symlinks and a substituted or appended Supabase root certificate.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from profile_inputs import FILES
    from stage import ROOT, SUPABASE_CA, archive_inputs
finally:
    sys.path.pop(0)


HERE = "aws/campus/profile/"
IGNORE = HERE + "Dockerfile.dockerignore"
RUNTIME = (
    "anchor_review", "source_question", "nova_profile", "nova_provider", "profile_replay",
    "bedrock_provider", "profile_storage", "profile_store", "profile_job", "profile_worker",
    "sol_evidence", "sol_guide", "sol_packet", "sol_publication", "sol_student", "sol_runtime",
)
# Explicit transitive imports for the accepted breadth plan. Do not bring
# along the private pairing gateway, account configuration or trial runners.
INTERVIEW = (
    "adaptive_interview", "adaptive_plan", "anchor_observations", "anchor_reader", "anchor_vision",
    "automatic_evidence", "automatic_interview", "automatic_pipeline", "automatic_synthesis",
    "breadth_plan", "calendar_places", "claim_graph", "claim_ranking", "comparative_selection",
    "conditional_deck", "connected_deck", "consolidated_plan", "discovery_deck", "dynamic_review",
    "interview_session", "portfolio_review", "progressive_review", "sol_anchors", "sol_discovery",
    "sol_grant", "sol_observations", "source_deck", "speculative_interview", "staged_interview",
)
INPUTS = tuple(sorted((
    *(name for name in FILES if name != HERE + "campus_profile.py"),
    *(HERE + name + ".py" for name in RUNTIME),
    *("aws/experiments/nova/" + name + ".py" for name in INTERVIEW),
    *("aws/private_sol/" + name + ".py" for name in ("engine", "local_counter", "vision", "discovery_inputs")),
    "semantic/src/written_ontology/anchor_selection.py",
    "semantic/src/written_ontology/interview_selection.py",
    "semantic/src/written_ontology/sol_fitness.py",
    HERE + "o200k_base.json",
    HERE + "Dockerfile", HERE + "requirements-worker.txt", IGNORE, SUPABASE_CA,
    "aws/campus/worker_components.py", "aws/campus/worker_root.py", "tools/origin_match.py", "tools/origin_evidence.py",
)))


def dockerignore():
    """Docker and the archive must agree even when invoked from a developer checkout."""
    return "**\n" + "".join("!" + name + "\n" for name in INPUTS)


def source(root=ROOT):
    if len(set(INPUTS)) != len(INPUTS):
        raise ValueError("Duplicate worker inputs")
    data = archive_inputs(root, INPUTS)
    with ZipFile(BytesIO(data)) as archive:
        if archive.read(IGNORE) != dockerignore().encode():
            raise ValueError("Review the profile Dockerfile.dockerignore against the worker manifest")
        for name in INPUTS:
            if name.endswith(".py"):
                compile(archive.read(name), name, "exec")
    return data


def _runtime_only(raw, name, omit):
    """Drop offline entry points, retaining the original source for runtime functions."""
    lines = raw.decode().splitlines(keepends=True)
    missing = set(omit)
    for node in ast.parse(raw, filename=name).body:
        key = None
        if isinstance(node, ast.FunctionDef):
            key = node.name
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
        if key in omit:
            missing.remove(key)
            lines[node.lineno-1:node.end_lineno] = [omit[key] + "\n"] + [""] * (node.end_lineno-node.lineno)
    if missing:
        raise ValueError("Review offline entry points in " + name)
    return "".join(lines).encode()


def _credit_parser(raw, name):
    """Preserve the generic credit splitter without any curated recording tables.

    The receipt ledger fingerprints both modules, including these smaller builds.
    """
    parts = []
    dictionary = name == "tools/music_dictionary.py"
    for node in ast.parse(raw, filename=name).body:
        if dictionary and isinstance(node, ast.AnnAssign) and node.target.id in {"SPLIT_SEPARATORS", "NAME_SUFFIXES"}:
            parts.append(ast.unparse(node))
        elif not dictionary and isinstance(node, ast.FunctionDef) and node.name == "split_credits":
            parts.append("from music_dictionary import SPLIT_SEPARATORS, NAME_SUFFIXES")
            if ast.get_docstring(node):
                del node.body[0]
            parts.append(ast.unparse(node))
    if len(parts) != 2:
        raise ValueError("Review credit parser")
    return ("\n\n".join(parts) + "\n").encode()


def verify_student(payload):
    """Check the exact bytes sent for the Linux build. Reject inline credentials or records."""
    from profile_dispatch import PILOT_PROJECT, REPLAY_PROJECT
    sensitive = re.compile(
        rb"(?i)-----BEGIN [^\n]*PRIVATE KEY|sb_(?:secret|publishable)_[a-z\d_-]{15,}|"
        rb"\bsk-(?:proj-)?[a-z\d_-]{20,}|\b(?:AKIA|ASIA)[A-Z\d]{16}\b|"
        rb"\beyJ[a-z\d_-]{15,}\.eyJ|https?://[a-z\d]{20}\.supabase\.co|"
        rb"\b[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}\b|/Users/|/home/|"
        rb"archive\.private|vision\.private|manifest\.private|synthetic-chess-v1")
    with ZipFile(BytesIO(payload)) as archive:
        if archive.namelist() != list(INPUTS):
            raise ValueError("Unreviewed file in student package")
        manifest = {}
        for name in INPUTS:
            data = archive.read(name)
            if (sensitive.search(data) or PILOT_PROJECT.encode() in data or REPLAY_PROJECT.encode() in data
                    or name.startswith(("out/", "work/", ".")) or name.endswith((".sql", ".jpg", ".png", ".private"))):
                raise ValueError("Review student package content in " + name)
            if name.endswith(".py"):
                compile(data, name, "exec")
            manifest[name] = sha256(data).hexdigest()
        return manifest


def _student_dockerfile(recipe, runtime):
    """Upgrade the student runtime only. Check the final loader after assembly."""
    # The original security index expired on 2026-12-31. Keep signature and
    # Valid-Until enforcement for both the OCR and runtime builder stages.
    security = b"debian-security/20261225T000000Z/ trixie-security main"
    words = b"dpkg-deb --extract wamerican_*.deb /tmp/words\n"
    identity = b'assert os.getuid() == os.getgid() == 65534 and pwd.getpwuid(65534).pw_name == "nobody"\n'
    if recipe.count(words) != 1 or recipe.count(identity) != 1 or recipe.count(security) != 2:
        raise ValueError("Review student runtime stage")
    recipe = recipe.replace(security, b"debian-security/20261230T000000Z/ trixie-security main")
    checks = b'''import subprocess
assert os.confstr("CS_GNU_LIBC_VERSION") == "glibc 2.44"
assert "Version: 2.44-7" in Path("/var/lib/dpkg/status").read_text().split("Package: libc6\\n", 1)[1].split("\\n\\n", 1)[0].splitlines()
subprocess.run(["/usr/bin/tesseract", "--version"], env=dict(os.environ, LD_BIND_NOW="1"), check=True)
'''
    return recipe.replace(words, words + runtime.rstrip() + b"\n").replace(identity, identity + checks)


def student_source(root=ROOT):
    """Build a separate target with no laptop login, private fixture loader or replay provider."""
    binding = HERE + "student_binding.py"
    runtime = HERE + "student_glibc.sh"
    with ZipFile(BytesIO(archive_inputs(root, (binding, runtime)))) as asset:
        provider = asset.read(binding)
        glibc = asset.read(runtime)
    result = BytesIO()
    with ZipFile(BytesIO(source(root))) as inputs, ZipFile(result, "w") as output:
        for entry in inputs.infolist():
            name = entry.filename
            data = inputs.read(name)
            if name == HERE + "Dockerfile":
                data = _student_dockerfile(data, glibc)
            elif name == HERE + "profile_replay.py":
                data = provider
            elif name in ("tools/music_dictionary.py", "tools/music_works.py"):
                data = _credit_parser(data, name)
            elif name == "tools/private_storage.py":
                data = _runtime_only(data, name, {"_project_key":
                    'def _project_key(ref):\n    raise StorageFailure("direct-login-disabled")'})
            elif name == "aws/private_sol/discovery_inputs.py":
                data = _runtime_only(data, name, dict.fromkeys(
                    ("ROOT", "SIM", "BASE", "_read", "_inputs", "build"), ""))
            output.writestr(entry, data, compress_type=ZIP_DEFLATED)
    payload = result.getvalue()
    verify_student(payload)
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New ZIP file to write")
    parser.add_argument("--student-sol", action="store_true")
    args = parser.parse_args()
    payload = student_source() if args.student_sol else source()
    with args.out.open("xb") as out:
        out.write(payload)
    print("Worker source SHA-256", sha256(payload).hexdigest())
