"""Report native dependencies from a stopped worker's docker export.

Requires GNU readelf on the inspection host. Never loads an image library,
honors an archive filename on the host or runs an image executable.
With --worker, verify the minimal filesystem. The older --check-tools
alone checks the permission-restricted Debian utility layout.
"""
import argparse
import json
import posixpath
from pathlib import PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile
import tempfile


INTERFACES = ("libxml2", "libexpat", "libicu", "libsasl2", "libsqlite3", "libtesseract",
              "liblept", "libarchive", "libfontconfig", "libcurl", "libldap", "libmount")


def needed(payload):
    with tempfile.NamedTemporaryFile() as file:
        file.write(payload)
        file.flush()
        text = subprocess.check_output(["readelf", "-d", file.name], text=True,
                                       env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, timeout=5)
    imports = re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", text)
    if len(imports) != text.count("(NEEDED)") or not (imports or "(NULL)" in text):
        raise ValueError("Incomplete dynamic section from readelf")
    return sorted(imports)


TOOLS = {"mount", "umount", "nsenter"}
OCR = "usr/bin/tesseract"
CODECS = ("libtiff", "libopenjp")
PILLOW_LIBS = "usr/local/lib/python3.12/site-packages/pillow.libs"
PILLOW_CODEC = re.compile(r"lib(?:tiff|openjp2)-[0-9a-f]+\.so(?:\.[0-9]+)*")
TIFF_TOOLS = {"fax2ps", "fax2tiff", "pal2rgb", "ppm2tiff", "raw2tiff", "rgb2ycbcr", "thumbnail"}
EXCLUDED = ("libarchive", "libcurl", "libldap", "liblber", "libsasl", "libxml2",
            "libexpat", "libicu", "libfontconfig", "libtesseract") + CODECS


def _forbidden(path):
    name = path.name
    return (name in TOOLS or name in TIFF_TOOLS or name.endswith((".pm", ".pmc"))
            or name.startswith(("libperl", "libmount", "libtesseract.so"))
            or re.fullmatch(r"perl(?:[0-9.]+|bug|doc|thanks|run|[0-9.]*-?static)?", name)
            or re.fullmatch(r"tiff[a-z0-9]+", name))


def _resolve(path, links):
    """Resolve a container path in the exported namespace, never on the host."""
    seen = set()
    while True:
        if path in seen or len(seen) > 40:
            raise ValueError("Circular image link")
        seen.add(path)
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            if prefix in links:
                path = "/".join([links[prefix], *parts[i:]])
                break
        else:
            return path


def _ocr_chain(graph, links):
    """Follow only the OCR executable's DT_NEEDED edges, excluding unrelated wheels."""
    if "libleptonica.so.6" not in graph.get(OCR, ()):
        raise ValueError("Missing OCR executable or direct Leptonica dependency")
    roots = ["usr/local/lib", "usr/lib/x86_64-linux-gnu", "lib/x86_64-linux-gnu",
             "usr/lib", "lib", "usr/lib64", "lib64"]
    pending = [OCR]
    checked = set()
    while pending:
        path = pending.pop()
        if path in checked:
            continue
        checked.add(path)
        for dep in graph[path]:
            if "/" in dep or dep.startswith(EXCLUDED):
                raise ValueError(f"Unexpected OCR dependency {path} -> {dep}")
            targets = {_resolve(root + "/" + dep, links) for root in roots}
            matches = targets & graph.keys()
            if len(matches) != 1:
                raise ValueError(f"Missing or ambiguous OCR dependency {path} -> {dep}")
            target, = matches
            if PurePosixPath(target).name.startswith(EXCLUDED):
                raise ValueError(f"Unexpected OCR library {target}")
            pending.append(target)
    return sorted(checked)


def inventory(archive, *, check_tools=False, worker=None):
    result = {"native_links": {}, "utilities": {}, "optional_files": [], "sqlite_fts5": {}}
    if worker is not None and (not check_tools or worker not in ("profile", "stickers")):
        raise ValueError("Expected a candidate worker with --check-tools")
    graph, links = {}, {}
    private_codecs, codec_imports = set(), set()
    expected = {"usr/bin/" + name for name in TOOLS}
    # Debian may install inert bash completions with the same basenames.
    modes = {path: 0o700 for path in expected}
    modes.update({"usr/share/bash-completion/completions/" + PurePosixPath(path).name: 0o644
                  for path in expected})
    verified = set()
    for member in archive:
        path = PurePosixPath(member.name)
        name = path.name
        name_in_image = str(path)
        mode = stat.S_IMODE(member.mode)
        if check_tools:
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Unexpected export path")
            if member.issym() or member.islnk():
                if name in TOOLS or name_in_image == OCR or name_in_image in links:
                    raise ValueError(f"Unexpected utility alias {path}")
                parent = str(path.parent) if member.issym() else ""
                links[name_in_image] = posixpath.normpath(posixpath.join("/", parent, member.linkname)).lstrip("/")
            if worker and not member.isdir():
                if _forbidden(path):
                    raise ValueError(f"Unexpected runtime component {path}")
                if name.startswith(CODECS):
                    # The Pillow wheel bundles private codecs for Python.
                    # They are never a substitute for a system or OCR library.
                    if (str(path.parent).lower() != PILLOW_LIBS or not PILLOW_CODEC.fullmatch(name)
                            or not member.isfile() or member.uid != 0 or mode & 0o022):
                        raise ValueError(f"Unexpected image codec {path}")
            if worker and name == "tesseract" and not member.isdir():
                if (worker != "profile" or name_in_image != OCR or not member.isfile()
                        or member.uid != 0 or not mode & 0o001 or mode & 0o022):
                    raise ValueError("Unexpected OCR executable or permissions")
        if name in TOOLS and member.isfile():
            if check_tools:
                if (name_in_image not in modes or name_in_image in verified or member.uid != 0
                        or stat.S_IFMT(member.mode) not in (0, stat.S_IFREG) or mode != modes[name_in_image]):
                    raise ValueError(f"Unexpected utility {member.name}: uid {member.uid}, mode {oct(member.mode)}")
                verified.add(name_in_image)
            result["utilities"][name_in_image] = oct(mode)
        if check_tools and member.isfile() and (worker or mode & 0o111) and mode & 0o6000:
            raise ValueError(f"Privileged executable {path}")
        if name.startswith(("libdigestmd5", "libxml2mod", "libxml2.py", "libxml2class.py")):
            result["optional_files"].append(member.name)
        if not member.isfile() or not (".so" in name or name in {"tesseract", "mount", "nsenter"}):
            continue
        # A static OCR executable can include the full Tesseract archive.
        limit_mib = 192 if worker == "profile" and name_in_image == OCR else 96
        if member.size > limit_mib * 1024 * 1024:
            raise ValueError("Unexpected binary size")
        data = archive.extractfile(member).read()
        if not data.startswith(b"\x7fELF"):
            if worker and name.startswith(CODECS):
                raise ValueError(f"Expected ELF for {path}")
            continue
        if name.startswith("libsqlite3"):
            result["sqlite_fts5"][member.name] = b"ENABLE_FTS5" in data
        imports = needed(data)
        if worker:
            if name.startswith(CODECS):
                private_codecs.add(name_in_image)
            for dep in imports:
                if dep.startswith(CODECS):
                    codec_imports.add(dep)
        if worker == "profile":
            if name_in_image in graph:
                raise ValueError("Duplicate ELF path")
            graph[name_in_image] = imports
        deps = [lib for lib in imports if lib.startswith(INTERFACES + CODECS)]
        if deps or name.startswith(("pyexpat.", "_sqlite3.")):
            result["native_links"][member.name] = deps
    if not result["sqlite_fts5"]:
        raise ValueError("Missing SQLite inventory")
    if check_tools and not worker and not expected <= verified:
        raise ValueError("Missing protected tools " + str(sorted(expected - verified)))
    if check_tools:
        protected = expected | {OCR} | {"bin/" + name for name in TOOLS | {"tesseract"}}
        for alias, destination in links.items():
            resolved = _resolve(destination, links)
            target = PurePosixPath(resolved)
            if resolved in protected or worker and (_forbidden(target) or target.name.startswith(CODECS)):
                raise ValueError(f"Unexpected utility alias {alias}")
        result["privileged_executables"] = []
    if worker == "profile":
        result["ocr_closure"] = _ocr_chain(graph, links)
    if worker:
        if codec_imports - {PurePosixPath(p).name for p in private_codecs}:
            raise ValueError("Unexpected system image codec dependency")
        result["pillow_private_codecs"] = sorted(private_codecs)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-tools", action="store_true")
    parser.add_argument("--worker", choices=("profile", "stickers"))
    args = parser.parse_args()
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as image:
        print("Native inventory " + json.dumps(inventory(image, **vars(args)), sort_keys=True))
