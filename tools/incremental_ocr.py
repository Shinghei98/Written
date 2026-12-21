"""Reuse only authenticated results of local OCR on identical, verified packet JPEGs."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import platform
import re
from select import select
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from written_ontology.sol_pipeline import _json
from written_ontology.sol_recall import sha
from written_ontology.sol_standalone import document


def _engine():
    """Bind recognition to local code, OS, executable, and language data."""
    def probe(flag):
        return subprocess.check_output([binary, flag], stderr=subprocess.STDOUT, timeout=10)

    here = Path(__file__).resolve()
    system = os.uname()
    identity = [sha(here), sha(here.with_name("prepare_internal_recall.py")),
                system.sysname, system.version, system.machine,
                [os.getenv(k) for k in ("LANG", "LC_ALL", "LC_CTYPE", "DEVELOPER_DIR")]]
    if sys.platform == "darwin" and (binary := shutil.which("swift")):
        # Vision ships with macOS. Its request settings live in this Swift file.
        identity += ["vision", platform.mac_ver()[0], sha(here.with_name("owner_photo_check.swift"))]
    elif binary := shutil.which("tesseract"):
        # The CLI defaults to English. Different installations may use different
        # weights with exactly the same Tesseract version.
        data = re.search(r'"([^"]+)"', probe("--list-langs").decode())
        if not data:
            return None
        identity += ["tesseract", sha(Path(data[1])/"eng.traineddata")]
    else:
        return None
    identity += [binary, sha(Path(binary)), sha256(probe("--version")).hexdigest()]
    return sha256(_json(identity).encode()).digest()


def _namespace(cache, run, key):
    try:
        root = cache.resolve()
        if (cache.is_symlink() or root.is_relative_to(Path(__file__).resolve().parents[1])
                or root.is_relative_to(run.resolve())):
            return None
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = cache.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return None
        if version := _engine():
            return hmac.digest(key, b"written-local-ocr-v1\0" + version, "sha256")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass  # An unsafe or unidentifiable cache cannot replace a local scan.
    return None


def _read(path, key):
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 2**20):
            return None
        tag, lines = json.loads(path.read_bytes())
        if (isinstance(lines, list) and all(isinstance(line, str) for line in lines)
                and hmac.compare_digest(tag, hmac.new(key, _json(lines).encode(), sha256).hexdigest())):
            return lines
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return None


def _save(path, key, lines):
    try:
        with TemporaryDirectory(dir=path.parent) as tmp:
            entry = Path(tmp)/"entry.json"
            document(entry, [hmac.new(key, _json(lines).encode(), sha256).hexdigest(), lines])
            entry.replace(path)
    except OSError:
        pass  # Even a failed write must preserve the current scan in the packet.


def scan(scratch, staged, cards, key, cache, recognize):
    """Scan one alias per distinct miss. Keep every alias in the evidence inventory."""
    namespace = _namespace(cache, scratch.parent, key)
    return _scan(scratch, staged, cards, namespace, cache, recognize, {})


def _scan(scratch, staged, cards, namespace, cache, recognize, readings):
    aliases = {row["file"]: card["image_sha256"] for row, card in zip(staged, cards, strict=True)}
    pending, entries = {}, {}
    for row in staged:
        digest = aliases[row["file"]]
        if digest in readings or digest in pending:
            continue
        if namespace:
            secret = hmac.digest(namespace, bytes.fromhex(digest), "sha256")
            path = cache / (sha256(secret).hexdigest() + ".json")
            if (lines := _read(path, secret)) is not None:
                readings[digest] = lines
                continue
            entries[digest] = (path, secret)
        pending[digest] = row
    if pending:
        fresh = recognize(scratch, list(pending.values()))
        for digest, row in pending.items():
            if row["file"] in fresh:  # Empty text is valid. Failed scans must be retried.
                readings[digest] = fresh[row["file"]]
                if digest in entries:
                    _save(*entries[digest], readings[digest])
    return {name: readings[digest] for name, digest in aliases.items() if digest in readings}


def _packet(process, rows):
    # Send opaque aliases and source type only. No imported OCR or captions.
    entries = [{k: row[k] for k in ("file", "kind")} for row in rows]
    process.stdin.write(_json({"photos": entries}).encode() + b"\n")
    process.stdin.flush()
    if not select([process.stdout], [], [], 180)[0]:
        raise TimeoutError("Local OCR packet timed out")
    raw = process.stdout.readline()
    if not raw:
        raise RuntimeError("Local OCR packet interrupted")
    replies = json.loads(raw)
    if not isinstance(replies, list):
        raise ValueError("Unexpected local OCR response")
    expected = {entry["file"] for entry in entries}
    found = {}
    for item in replies:
        name, lines = item["file"], item["text"]
        if (name not in expected or name in found or not isinstance(lines, list)
                or not all(isinstance(line, str) for line in lines)):
            raise ValueError("Unexpected local OCR response")
        found[name] = lines
    return found


@contextmanager
def packet_reader(scratch, key, cache, recognize, *, eager=False):
    """Share one local Vision process. Optionally overlap its setup with downloads."""
    namespace = _namespace(cache, scratch.parent, key) if cache is not None else None
    # Keep custom readers and non-Mac imports on their supplied implementation.
    native = (sys.platform == "darwin" and getattr(recognize, "__name__", "") == "_scan_images"
              and getattr(recognize, "__module__", "") == "prepare_internal_recall"
              and shutil.which("swift"))
    readings = {}
    process = None
    with ExitStack() as stack:
        def start():
            nonlocal process
            if process is None:
                command = [native, "-module-cache-path", str(scratch / "swift-cache"),
                           str(Path(__file__).with_name("owner_photo_check.swift")),
                           "--packet-stream", str(scratch / "jpg")]
                process = stack.enter_context(subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL))
            return process

        def read(folder, rows):
            if not native:
                return recognize(folder, rows)
            return _packet(start(), rows)

        def batch(staged, cards):
            if len(staged) > 25 or len({row["file"] for row in staged}) != len(staged):
                raise ValueError("Expected at most 25 distinct OCR aliases")
            return _scan(scratch, staged, cards, namespace, cache, read, readings)

        if eager and native:
            start()
        try:
            yield batch
        except BaseException:
            if process is not None:
                process.kill()
            raise
