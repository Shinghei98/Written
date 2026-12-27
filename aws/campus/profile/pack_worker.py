"""Assemble the deployment source archive without any AWS or project credentials.

From the repository root, with a new temporary output directory:

  python3.12 -B aws/campus/profile/pack_worker.py --out "$work/worker.zip"
  unzip -q "$work/worker.zip" -d "$work/context"
  docker build --platform linux/amd64 -f "$work/context/aws/campus/profile/Dockerfile" "$work/context"

Use the resulting image digest in the task definition. This tool never pushes it.
"""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile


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
RUNTIME = ("anchor_review", "profile_replay", "bedrock_provider", "profile_storage", "profile_store", "profile_job", "profile_worker")
INPUTS = tuple(sorted((
    *(name for name in FILES if name != HERE + "campus_profile.py"),
    *(HERE + name + ".py" for name in RUNTIME),
    "semantic/src/written_ontology/anchor_selection.py",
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New ZIP file to write")
    args = parser.parse_args()
    payload = source()
    with args.out.open("xb") as out:
        out.write(payload)
    print("Worker source SHA-256", sha256(payload).hexdigest())
