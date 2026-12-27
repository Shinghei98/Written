"""Assemble a shell-free amd64 root from installed, signed Debian package payloads.

Only run in the disposable Docker build stage. Copy the exact installed status
stanza and a file list for every Debian package contributing to this runtime.
CPython, wheel metadata and the application come from the pinned Python stage.
"""
from pathlib import Path
import argparse
import os
import shutil
import subprocess


# Data and executable files are selected explicitly. For shared library packages
# take all of their runtime objects, including SONAME links and the ELF loader.
DATA = {
    "base-files": ("/usr/lib/os-release", "/etc/debian_version"),
    "tzdata": ("/usr/share/zoneinfo",),
    "ca-certificates": ("/etc/ssl/certs/ca-certificates.crt",),
    "openssl": ("/etc/ssl/openssl.cnf",),
}
PROFILE = {
    "coreutils": ("/usr/bin/timeout",),
    "tesseract-ocr-eng": ("/usr/share/tesseract-ocr/5/tessdata/eng.traineddata",),
    "written-tesseract-ocr": ("/usr/bin/tesseract",),
}
LIBS = ("libc6", "libgcc-s1", "libstdc++6", "libssl3t64", "zlib1g", "libbz2-1.0",
        "libffi8", "liblzma5", "libsqlite3-0", "libcrypt1", "libreadline8t64",
        "libtinfo6", "libncursesw6", "libgdbm6t64", "libgdbm-compat4t64",
        "libzstd1", "libmpdec4")
OCR_LIBS = ("libjpeg62-turbo", "libpng16-16t64", "written-leptonica6")


def query(*args):
    return subprocess.check_output(["dpkg-query", *args], text=True)


def assemble(worker, root):
    if root.exists() or not root.is_absolute() or query("-W", "-f=${Architecture}", "libc6") != "amd64":
        raise ValueError("Expected an empty amd64 build root")
    root.mkdir(mode=0o755)
    info = root / "var/lib/dpkg/info"
    info.mkdir(parents=True)
    status = Path("/var/lib/dpkg/status").read_text().strip().split("\n\n")
    records = {p.split("\n", 1)[0].removeprefix("Package: "): p for p in status
               if "\nStatus: install ok installed\n" in p}
    data = dict(DATA)
    if worker == "profile":
        data.update(PROFILE)
    selected = set(data) | (set(LIBS) & records.keys())
    if worker == "profile":
        selected.update(OCR_LIBS)

    def put(src):
        path = Path(src)
        target = root / path.relative_to("/")
        target.parent.mkdir(exist_ok=True, parents=True)
        if path.is_symlink():
            target.symlink_to(os.readlink(path))
        elif path.is_dir():
            shutil.copytree(path, target, symlinks=True)
        else:
            shutil.copy2(path, target)

    for name in sorted(selected):
        paths = data.get(name)
        if paths is None:
            paths = [s for s in query("-L", name).splitlines()
                     if s.startswith(("/usr/lib/", "/usr/lib64/", "/lib/", "/lib64/"))
                     and ".so" in Path(s).name and not Path(s).is_dir()]
            if not paths:
                raise ValueError("Missing library files for " + name)
        for path in paths:
            put(path)
        # Some Debian documentation directories are symlinks to a sibling package.
        doc = Path("/usr/share/doc", name)
        if doc.is_dir():
            shutil.copytree(doc.resolve(), root / doc.relative_to("/"), symlinks=True)
        files = []
        for path in map(Path, paths):
            if path.is_dir():
                files.extend(str(p) for p in path.rglob("*") if p.is_file() or p.is_symlink())
            else:
                files.append(str(path))
        if doc.is_dir():
            files.extend(str(p) for p in doc.rglob("*") if p.is_file())
        (info / (name + ".list")).write_text("\n".join(sorted(files)) + "\n")
    (info.parent / "status").write_text("\n\n".join(records[n] for n in sorted(selected)) + "\n\n")

    # Debian trixie uses merged /usr paths. The interpreter is addressed by
    # its conventional /lib64 link even when libpython lives under /usr/local.
    for directory in ("lib", "lib64"):
        target = root / directory
        if not target.exists():
            target.symlink_to("usr/" + directory)
    (root / "etc/os-release").symlink_to("../usr/lib/os-release")
    (root / "etc/localtime").symlink_to("../usr/share/zoneinfo/Etc/UTC")
    (root / "etc/passwd").write_text("nobody:x:65534:65534:Worker:/nonexistent:/usr/sbin/nologin\n")
    (root / "etc/group").write_text("nogroup:x:65534:\n")
    (root / "etc/nsswitch.conf").write_text("passwd: files\ngroup: files\nhosts: files dns\n")
    (root / "tmp").mkdir()
    (root / "tmp").chmod(0o1777)
    put("/usr/local/bin/python3.12")
    for alias in ("python", "python3"):
        (root / "usr/local/bin" / alias).symlink_to("python3.12")
    for path in Path("/usr/local/lib").glob("libpython*.so*"):
        put(path)
    # The standard uuid module has a portable implementation. No need to
    # ship libuuid or the optional _uuid extension. Retain all wheel RECORDs.
    def omit(directory, files):
        directory = Path(directory)
        if directory.name == "lib-dynload":
            return [f for f in files if f.startswith("_uuid.")]
        if directory == Path("/usr/local/lib/python3.12"):
            return {"ensurepip", "idlelib", "tkinter", "turtledemo", "test", "config-3.12-x86_64-linux-gnu"}
        if directory.name == "site-packages":
            return [f for f in files if f == "pip" or f.startswith("pip-")]
        return []
    shutil.copytree("/usr/local/lib/python3.12", root / "usr/local/lib/python3.12", symlinks=True, ignore=omit)
    shutil.copytree("/app", root / "app", ignore=shutil.ignore_patterns("worker_root.py"))


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("worker", choices=("profile", "stickers"))
    assemble(arg.parse_args().worker, Path("/rootfs"))
