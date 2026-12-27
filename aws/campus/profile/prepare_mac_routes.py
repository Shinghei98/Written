"""Prepare two reviewed 0547 supervisor scripts in a new private directory.

No launchd calls, program execution, credential access or installed-file writes.
Only the two route changes from 26bb8fd are backported. The original 0547
install has hometown changes beyond its git base that must survive the merge.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[3]
CHANGE = "26bb8fd0b86aa747f9b1142f20c0618888fb6f83"
ORIGINAL = {
    "internal_testers.py": "f49389a4fe6f7e1bebc80b3370411126db5d803ffb69cb41fd0fdae93b7cbb65",
    "personality_worker.py": "e24a1d598b46cab6488f18d2fcd50012e71eef807a2dbf27a7d7f17c5509f167",
}
ROUTED = {
    "internal_testers.py": "3b0f43a61405fee39e3f2c91c4c8811a875aa97dd09afb4de953c5822cb9579c",
    "personality_worker.py": "ea7390e65ee0cdc2c3c9bbcae99c84492581463d2d6f83ec55a35191117c0f55",
}


def git(*args):
    return subprocess.run(["git", "--no-replace-objects", *args], cwd=ROOT, capture_output=True,
                          timeout=15, check=True).stdout


def prepare(installed, out):
    if out.resolve().is_relative_to(installed.resolve()):
        raise ValueError("output inside live installation")
    result = {}
    with TemporaryDirectory() as work:
        old, base, new = (Path(work) / key for key in ("old", "base", "new"))
        for name, expected in ORIGINAL.items():
            path = installed / "tools" / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("missing or linked script")
            source = path.read_bytes()
            if sha256(source).hexdigest() != expected:
                raise ValueError("unknown installed version")
            old.write_bytes(source)
            base.write_bytes(git("cat-file", "blob", f"{CHANGE}^:tools/{name}"))
            new.write_bytes(git("cat-file", "blob", f"{CHANGE}:tools/{name}"))
            result[name] = git("merge-file", "--stdout", old, base, new)
            if sha256(result[name]).hexdigest() != ROUTED[name]:
                raise ValueError("unreviewed merge")
            compile(result[name], name, "exec")
    out.mkdir(mode=0o700)
    for name, script in result.items():
        with (out / name).open("xb") as file:
            file.write(script)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--installed", type=Path, required=True, help="0547 directory containing tools/")
    parser.add_argument("--out", type=Path, required=True, help="New directory outside the installation")
    args = parser.parse_args()
    try:
        prepare(args.installed, args.out)
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError):
        parser.error("check the installed version, local git history and fresh output path")
    print("Both reviewed route guards prepared. The installed supervisor is unchanged.")


if __name__ == "__main__":
    main()
