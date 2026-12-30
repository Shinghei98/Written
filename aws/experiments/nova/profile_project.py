"""Opt-in OpenAI profile project provisioning and synthetic probes.

--check reads project metadata with OPENAI_ADMIN_KEY. --create also provisions
one service account and stores its key outside the repository. --probe makes
two bounded paid calls, using WRITTEN_PROFILE_OPENAI_API_KEY or the saved key.
An environment key by itself cannot identify a project or prove residency.
Run as a standalone process. There are no retries or alternate regions.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw
import anchor_reader as reader


NAME = "Written Production"
RESIDENCY = "US_STORAGE_PROCESSING"
SERVICE = "written-production-profile"
PROFILE = "WRITTEN_PROFILE_OPENAI_API_KEY"
FILE = "production-profile.json"
PROJECTS = "/v1/organization/projects"
LIMIT = 512


class _Stop(Exception):
    """Only fixed codes may leave this command."""


def _require(ok, code="invalid-admin-response"):
    if not ok:
        raise _Stop(code)


def _key(value):
    return type(value) is str and re.fullmatch(r"[!-~]+", value)


def _admin(path, body=None):
    key = os.environ.get("OPENAI_ADMIN_KEY")
    _require(_key(key), "missing-admin-key")
    conn = HTTPSConnection("api.openai.com", timeout=30)
    try:
        conn.request("GET" if body is None else "POST", path,
                     body=None if body is None else json.dumps(body).encode(),
                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with conn.getresponse() as response:
            _require(response.status in (200, 201), "admin-request-rejected")
            _require(response.getheader("Content-Type", "").partition(";")[0] == "application/json")
            data = response.read(1048577)
            _require(len(data) <= 1048576)
            obj = reader._decode(data)
            _require(type(obj) is dict)
            return obj
    finally:
        conn.close()


def _id(value):
    _require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]+", value))
    return value


def _lookup(path, name):
    """Traverse the complete listing before deciding it is safe to create."""
    after = ""
    seen = set()
    found = None
    while True:
        page = _admin(path + "?limit=100" + after)
        rows = page["data"]
        _require(type(rows) is list and type(page["has_more"]) is bool)
        for item in rows:
            _require(type(item["name"]) is str)
            if item["name"].strip().casefold() == name.casefold():
                _require(found is None and item["name"] == name, "ambiguous-name")
                found = _id(item["id"])
        if not page["has_more"]:
            return found
        cursor = _id(page["last_id"])
        _require(rows and cursor == rows[-1]["id"] and cursor not in seen)
        seen.add(cursor)
        after = "&after=" + cursor


def _project(create):
    pid = _lookup(PROJECTS, NAME)
    if pid is None:
        _require(create, "project-not-found")
        pid = _id(_admin(PROJECTS, {"name": NAME, "residency": RESIDENCY})["id"])
    project = _admin(f"{PROJECTS}/{pid}")
    _require(project.get("id") == pid and project.get("name") == NAME
             and project.get("status") == "active" and project.get("residency") == RESIDENCY,
             "project-verification-failed")
    return pid


@contextmanager
def _storage(create):
    base = Path.home() / ".config"
    directory = base / "written"
    _require(not directory.resolve().is_relative_to(Path(__file__).resolve().parents[3]),
             "unsafe-storage")
    if create:
        base.mkdir(mode=0o700, exist_ok=True)
    parent = base.lstat()
    _require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.getuid()
             and not parent.st_mode & 0o022, "unsafe-storage")
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        _require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
                 "unsafe-storage")
        fcntl.flock(fd, (fcntl.LOCK_EX if create else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def _saved(directory):
    try:
        fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                 and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= 16384,
                 "unsafe-or-incomplete-key-file")
        saved = reader._decode(f.read(16385))
        _require(_key(saved["key"]) and _id(saved["project"]) and _id(saved["account"]),
                 "invalid-key-file")
        return saved


def _provision():
    _require(_key(os.environ.get("OPENAI_ADMIN_KEY")), "missing-admin-key")
    _require(PROFILE not in os.environ, "explicit-profile-key-present")
    with _storage(True) as directory:
        saved = _saved(directory)
        pid = _project(create=saved is None)
        service = f"{PROJECTS}/{pid}/service_accounts"
        if saved:
            _require(saved["project"] == pid and _lookup(service, SERVICE) == saved["account"],
                     "saved-account-mismatch")
            _require(saved["key"] != os.environ["OPENAI_ADMIN_KEY"], "invalid-service-key")
            return saved["key"]
        _require(_lookup(service, SERVICE) is None, "existing-account-without-key")
        # Reserve the file before requesting a one-time key. Any ambiguous
        # failure leaves a marker requiring reconciliation before another POST.
        flags = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY
        with os.fdopen(os.open(FILE, flags, 0o600, dir_fd=directory), "wb") as f:
            account = _admin(service, {"name": SERVICE})
            key = account["api_key"]["value"]
            _require(account.get("name") == SERVICE and _key(key)
                     and key != os.environ["OPENAI_ADMIN_KEY"], "invalid-service-key")
            record = dict(project=pid, account=_id(account["id"]), key=key)
            f.write(json.dumps(record).encode())
            f.flush()
            os.fsync(f.fileno())
        return key


def saved_binding():
    """Explicit local operator route only. Never try a different key on error."""
    try:
        with _storage(False) as directory:
            saved = _saved(directory)
            if saved and saved["key"] != os.environ.get("OPENAI_ADMIN_KEY"):
                return saved["project"], saved["key"]
    except Exception:
        pass
    raise reader.ReaderError("missing-profile-key")


def _probe(model, *, saved_project=False):
    vision = model == reader.LUNA
    schema = dict(type="object", required=["answer"], additionalProperties=False,
                  properties=dict(answer=(dict(type="string", enum=["triangle", "square", "circle"])
                                          if vision else dict(type="integer"))))
    prompt = "Identify the shape on white." if vision else "What is 17 plus 8?"

    def reserve(*, model: str, body_bytes, image_count, max_output_tokens):
        return (model == (reader.LUNA if vision else reader.SOL) and 0 < body_bytes <= 32768
                and image_count == int(vision) and max_output_tokens == LIMIT)

    try:
        with TemporaryDirectory() as tmp:
            images = ()
            if vision:
                image = Image.new("RGB", (160, 160), "white")
                ImageDraw.Draw(image).polygon([(80, 15), (145, 145), (15, 145)], fill="blue")
                path = Path(tmp) / "shape.jpg"
                image.save(path, format="JPEG")
                images = (path,)
            result, _ = reader.call(prompt, schema, model=model, transport="api", images=images,
                                    max_output_tokens=LIMIT, timeout=60, reserve=reserve,
                                    saved_project=saved_project)
            return "passed" if result["answer"] == ("triangle" if vision else 25) else "wrong-answer"
    except reader.ReaderError as exc:
        if str(exc) in ("api-rejected", "api-uncertain", "invalid-response", "invalid-output"):
            return str(exc)
    except Exception:
        pass
    return "probe-failed"


def main(args):
    report = {}
    try:
        switches = set(args)
        _require(switches and len(switches) == len(args)
                 and switches <= {"--check", "--create", "--probe"}
                 and not {"--check", "--create"} <= switches, "invalid-options")
        key = os.environ.get(PROFILE)
        if "--create" in switches:
            key = _provision()
            report["project"] = "verified-active-us-account-saved"
        elif "--check" in switches:
            checked_project = _project(create=False)
            report["project"] = "verified-active-us"
        if "--probe" in switches:
            use_file = key is None or "--create" in switches
            if key is None:
                try:
                    with _storage(False) as directory:
                        saved = _saved(directory)
                        if saved and "--check" in switches:
                            accounts = f"{PROJECTS}/{checked_project}/service_accounts"
                            _require(saved["project"] == checked_project
                                     and _lookup(accounts, SERVICE) == saved["account"],
                                     "saved-account-mismatch")
                        key = saved["key"] if saved else None
                except FileNotFoundError:
                    pass
            _require(_key(key) and key != os.environ.get("OPENAI_ADMIN_KEY"), "missing-profile-key")
            report["key_origin"] = "saved-service-account" if use_file else "project-unverified"
            for model in (reader.SOL, reader.LUNA):
                report[model] = _probe(model, saved_project=use_file)
    except _Stop as exc:
        report["error"] = str(exc)
    except Exception:
        report["error"] = "request-or-storage-failed"
    print(json.dumps(report, sort_keys=True))
    return int("error" in report or any(report.get(m, "passed") != "passed"
                                        for m in (reader.SOL, reader.LUNA)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
