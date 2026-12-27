"""Check the installed files and Debian packages behind the worker scan findings.

Run during the image build, or pass --export to read a stopped container's
docker export tar stream. Neither path invokes worker code or extracts a tar.
"""
import argparse
import json
import os
import re
from pathlib import Path, PurePosixPath
import sys
import tarfile


STATUS = "var/lib/dpkg/status"
ENTRIES = {"profile": "app/aws/campus/profile/profile_worker.py",
           "stickers": "app/tools/sticker_worker.py"}
BLOCKED = {"libtiff-tools", "libmodule-load-perl", "libcpan-meta-yaml-perl"}
OCR = "written-tesseract-ocr"
OCR_VERSION = "5.5.0-1+written2"
LEPT = "written-leptonica6"
LEPT_VERSION = "1.84.1-4+written1"
COMMON = {"libc6", "libssl3t64", "libsqlite3-0", "ca-certificates", "tzdata", "base-files"}
PROFILE = {"coreutils", "tesseract-ocr-eng", OCR, LEPT}
LOCAL = {OCR: (OCR_VERSION, "tesseract (5.5.0-1)"), LEPT: (LEPT_VERSION, "leptonlib (1.84.1-4)")}
SOURCE = re.compile(r"([a-z0-9][a-z0-9+.-]*)(?: \([a-zA-Z0-9.+:~\-]+\))?")
WHEEL = re.compile(r"usr/local/lib/python3\.12/site-packages/pillow\.libs/lib(?:tiff|openjp2)-[0-9a-f]+\.so(?:\.[0-9]+)*", re.I)
INFO = "var/lib/dpkg/info/"
EXTRA_RUNTIME = ("libxml2", "libexpat1", "libarchive", "libcurl", "libldap", "libsasl2",
                 "libicu", "libfontconfig", "libtesseract", "tesseract-ocr", "cmake", "g++",
                 "make", "dpkg-dev", "libleptonica-dev")


def filesystem(root):
    def fail(error):
        raise error

    for directory, dirs, files in os.walk(root, onerror=fail):
        if Path(directory) == root:
            dirs[:] = [d for d in dirs if d not in {"proc", "sys", "dev"}]
        for name in dirs + files:
            file = Path(directory, name)
            path = file.relative_to(root).as_posix()
            yield path, file.read_bytes() if path == STATUS and not file.is_symlink() else None


def exported(stream):
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Unexpected export path")
            data = None
            if str(path) == STATUS:
                if not member.isfile() or member.size > 8 * 1024 * 1024:
                    raise ValueError("Invalid dpkg database")
                data = archive.extractfile(member).read()
            yield str(path), data


def _database(data, candidate):
    packages, sources = {}, {}
    for paragraph in data.decode().strip().split("\n\n"):
        fields = {}
        for line in paragraph.splitlines():
            field, _, value = line.partition(":")
            if field not in {"Package", "Source", "Version", "Status", "Architecture"}:
                continue
            if field in fields or not value.strip():
                raise ValueError("Invalid or duplicate dpkg field " + field)
            fields[field] = value.strip()
        if not fields.get("Status", "").endswith(" ok installed"):
            if candidate:
                raise ValueError("Stale package record")
            continue
        package, version = fields.get("Package", ""), fields.get("Version", "")
        source = fields.get("Source", package)
        match = SOURCE.fullmatch(source)
        if not match or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", package) or not version:
            raise ValueError("Malformed dpkg package")
        if package in packages:
            raise ValueError("Duplicate package " + package)
        if package in BLOCKED or package.startswith("perl-modules-"):
            raise ValueError("Unexpected worker package " + package)
        if candidate:
            if fields["Status"] not in {"install ok installed", "hold ok installed"}:
                raise ValueError("Stale package record")
            if fields.get("Architecture") not in {"amd64", "all"}:
                raise ValueError("Unexpected package architecture")
            if any(n in {"mount", "umount", "nsenter", "libleptonica6", "openjpeg2"}
                   or n.startswith(("perl", "libperl", "tiff", "libtiff", "util-linux",
                                    "libmount", "libopenjp")) for n in (package, match[1])):
                raise ValueError("Forbidden worker package or source " + package)
            if package.startswith(EXTRA_RUNTIME) and package != "tesseract-ocr-eng":
                raise ValueError("Unexpected worker package " + package)
        packages[package] = version
        sources[package] = source
    return packages, sources


def inspect(worker, entries, *, candidate=False):
    """Inspect new minimal images separately from the historical Debian base."""
    required = {ENTRIES[worker], "usr/local/bin/python", STATUS}
    if candidate:
        required.update(("etc/os-release", "etc/ssl/certs/ca-certificates.crt"))
        if worker == "profile":
            required.update(("usr/bin/timeout", "usr/bin/tesseract",
                             "usr/share/tesseract-ocr/5/tessdata/eng.traineddata"))
            required.update(f"usr/share/doc/{package}/copyright" for package in LOCAL)
    packages, sources, lists = {}, {}, set()
    for path, data in entries:
        required.discard(path)
        base = PurePosixPath(path).name
        if candidate:
            if path.startswith(INFO) and path.endswith(".list"):
                owner = base[:-5].removesuffix(":amd64")
                if owner in lists:
                    raise ValueError("Duplicate package file list")
                lists.add(owner)
            if (base in {"mount", "umount", "nsenter", "tiffcrop", "tiff2pdf"}
                    or base.endswith((".pm", ".pmc")) or re.fullmatch(r"perl[0-9.]*", base)
                    or base.startswith(("libdigestmd5", "libxml2mod", "libxml2.py",
                                        "libxml2class.py", "libmount", "libperl"))
                    or (base.startswith(("libtiff", "libopenjp")) and not WHEEL.fullmatch(path))):
                raise ValueError("Unexpected runtime file " + path)
        if ("/" + path).endswith(("/Module/Load.pm", "/Module/Load.pmc", "/CPAN/Meta/YAML.pm",
                                  "/CPAN/Meta/YAML.pmc", "/tiffcrop")):
            raise ValueError("Unexpected Perl module or tiffcrop in worker filesystem")
        if path == STATUS:
            if not data or packages:
                raise ValueError("Missing or duplicate dpkg database")
            packages, sources = _database(data, candidate)
    if candidate:
        expected = COMMON | (PROFILE if worker == "profile" else set())
        if packages.keys() != lists:
            raise ValueError("Missing or stale package file lists")
        if worker == "profile":
            for package, record in LOCAL.items():
                if (packages.get(package), sources.get(package)) != record:
                    raise ValueError("Unverified local OCR package " + package)
        elif (PROFILE - {"coreutils"}) & packages.keys():
            raise ValueError("Unexpected OCR in sticker image")
    else:
        expected = {"perl-base"}
        if worker == "profile":
            expected.update(("libtiff6", "tesseract-ocr"))
    if required or not expected <= packages.keys():
        raise ValueError("Incomplete or wrong worker image")
    report = {"worker": worker, "installed": {k: packages[k] for k in sorted(expected)},
              "absent": ["Module::Load", "CPAN::Meta::YAML", "tiffcrop"]}
    if candidate:
        report.update(installed=packages, sources=sources)
        report["absent"].extend(["perl", "util-linux", "system libtiff", "system OpenJPEG"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worker", choices=ENTRIES)
    parser.add_argument("--export", action="store_true", help="Read a docker export stream from stdin")
    parser.add_argument("--candidate", action="store_true", help="Require the reduced runtime for a new export")
    args = parser.parse_args()
    entries = exported(sys.stdin.buffer) if args.export else filesystem(Path("/"))
    print(json.dumps(inspect(args.worker, entries, candidate=args.candidate or not args.export), sort_keys=True))
