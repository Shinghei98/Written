"""Prepare two minimal Linux amd64 build contexts, without credentials.

    python3.12 -B aws/campus/pack_pilot.py --out out/campus-pilot-build

On a clean Linux builder, verify source.zip against its independently recorded
digest before extracting it. Run these commands in the extracted directory.
Neither command starts the worker entry point or publishes the image.

    docker build --platform linux/amd64 -t written-profile:check -f profile/aws/campus/profile/Dockerfile profile
    docker build --platform linux/amd64 -t written-stickers:check -f stickers/aws/stickers/Dockerfile stickers
"""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZipInfo

import stage

sys.path.insert(0, str(Path(__file__).resolve().parent / "profile"))
try:
    import pack_worker
finally:
    sys.path.pop(0)


STICKERS = "aws/stickers/Dockerfile"
STICKER_INPUTS = tuple(name for name in stage.INPUTS
                       if not name.startswith("aws/campus/inference/") and name != "tools/sol_wire.py")


def sticker_source(root):
    payload = stage.archive_inputs(root, STICKER_INPUTS)
    with ZipFile(BytesIO(payload)) as archive:
        ignore = STICKERS + ".dockerignore"
        rules = [line for line in archive.read(ignore).decode().splitlines()
                 if line and not line.startswith("#")]
        expected = {"!" + name for name in STICKER_INPUTS if name not in (STICKERS, ignore)}
        if rules[:1] != ["**"] or set(rules[1:]) != expected or len(rules) != len(expected) + 1:
            raise ValueError("Review sticker Dockerfile.dockerignore against the worker manifest")
        for name in archive.namelist():
            if name.endswith(".py"):
                compile(archive.read(name), name, "exec")
    return payload


def packages(root=stage.ROOT):
    workers = {"profile": pack_worker.source(root), "stickers": sticker_source(root)}
    recipes = {"profile": pack_worker.HERE + "Dockerfile", "stickers": STICKERS}
    combined = BytesIO()
    with ZipFile(combined, "w") as out:
        for lane, payload in workers.items():
            with ZipFile(BytesIO(payload)) as source:
                recipe = source.read(recipes[lane]).decode()
                # The Python smoke checks contain "from … import …" in heredocs.
                base = [line for line in recipe.splitlines() if re.match(r"^\s*FROM\s", line, re.I)
                        and not re.match(r"^\s*from [\w.]+ import ", line)]
                pinned = "FROM python:3.12-slim-trixie@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd"
                expected = [pinned + " AS runtime-builder", "FROM scratch"]
                if lane == "profile":
                    expected.insert(0, pinned + " AS ocr-builder")
                if base != expected:
                    raise ValueError(f"Unpinned {lane} worker base")
                for member in source.infolist():
                    entry = ZipInfo(lane + "/" + member.filename, member.date_time)
                    entry.external_attr = member.external_attr
                    out.writestr(entry, source.read(member), compress_type=member.compress_type)
    return {"profile.zip": workers["profile"], "stickers.zip": workers["stickers"],
            "source.zip": combined.getvalue()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="A new directory")
    out = parser.parse_args().out
    payloads = packages()
    out.mkdir(mode=0o700, parents=True)
    checksums = ""
    for name, payload in payloads.items():
        (out / name).write_bytes(payload)
        checksums += f"{sha256(payload).hexdigest()}  {name}\n"
    (out / "SHA256SUMS").write_text(checksums)
    print(checksums, end="")


if __name__ == "__main__":
    main()
