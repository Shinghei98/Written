"""Read a single participant's private Storage objects over reusable HTTPS connections."""
from __future__ import annotations

from collections import Counter
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
import json
import os
import random
import re
import ssl
import subprocess
import threading
import time
from uuid import UUID, uuid4


class StorageFailure(RuntimeError):
    """A bounded diagnostic code only. Never include a URL, key, name or HTTP body."""


def checked_root(owner, root):
    """Allow only this owner's original folder or one canonical generation beneath it."""
    if not isinstance(owner, UUID) or not owner.int or not isinstance(root, str):
        raise StorageFailure("storage-scope")
    if root != str(owner):
        account, _, generation = root.partition("/")
        if account != str(owner) or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", generation):
            raise StorageFailure("storage-scope")
    return root


MANIFEST_SCHEMA = "written-photo-manifest-v2"
OBJECT_LIMIT = 5 * 1024 * 1024  # Per Storage object, never per camera roll.


def is_manifest_page(name):
    return isinstance(name, str) and re.fullmatch(r"manifest-[0-9a-f]{64}\.json", name) is not None


def _page_entries(root):
    if not isinstance(root, dict):
        raise ValueError("Invalid photo manifest")
    if root.get("schema") != MANIFEST_SCHEMA and "pages" not in root:
        if not isinstance(root.get("photos"), list):
            raise ValueError("Missing photo list")
        return []
    pages = root.get("pages")
    if (root.get("schema") != MANIFEST_SCHEMA or "photos" in root
            or not isinstance(pages, list) or not pages or type(root.get("count")) is not int):
        raise ValueError("Invalid photo index")
    names = set()
    total = 0
    for entry in pages:
        if (not isinstance(entry, dict) or entry.keys() != {"file", "count"}
                or not is_manifest_page(entry["file"]) or entry["file"] in names
                or type(entry["count"]) is not int or not 1 <= entry["count"] <= 500):
            raise ValueError("Invalid photo page reference")
        total += entry["count"]
        names.add(entry["file"])
    if root["count"] != total:
        raise ValueError("Incorrect photo index count")
    return pages


def manifest_pages(raw):
    """Only the active root can select page objects. Never list by prefix."""
    return [entry["file"] for entry in _page_entries(json.loads(raw))]


def check_manifest_page(name, body):
    if (not isinstance(body, bytes) or not 0 < len(body) <= OBJECT_LIMIT
            or name != "manifest-" + sha256(body).hexdigest() + ".json"):
        raise ValueError("Photo page content mismatch")


def expand_manifest(raw, read_page):
    """Reassemble ordered, verified pages for the existing validators and receipt.

    Preserve legacy receipts byte for byte. Only one page needs decoding at a
    time, even when the combined manifest exceeds the per-object byte limit.
    """
    root = json.loads(raw)
    pages = _page_entries(root)
    if not pages:
        return raw
    del root["schema"], root["pages"]

    def encode(value):
        return json.dumps(value, sort_keys=True, ensure_ascii=False,
                          allow_nan=False, separators=(",", ":")).encode("utf-8")

    out = BytesIO()
    out.write(encode(root)[:-1])  # Root always contains the verified total.
    out.write(b',"photos":[')
    for i, entry in enumerate(pages):
        name = entry["file"]
        payload = read_page(name)
        check_manifest_page(name, payload)
        rows = json.loads(payload)
        if (not isinstance(rows, list) or len(rows) != entry["count"]
                or not all(isinstance(row, dict) for row in rows)):
            raise ValueError("Photo page is incomplete")
        if i:
            out.write(b",")
        out.write(encode(rows)[1:-1])
    out.write(b"]}")
    return out.getvalue()


def _project_key(ref):
    # Use an explicitly configured key only with its matching project.
    key = os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if key and os.environ.get("SUPABASE_URL", "").rstrip("/") == f"https://{ref}.supabase.co":
        return key
    # The installed worker already uses this login. Keep output in memory and
    # never pass a key in argv, process environment, logs or another subprocess.
    try:
        result = subprocess.run(
            ["supabase", "projects", "api-keys", "--project-ref", ref, "--reveal", "--output", "json"],
            capture_output=True, timeout=30)
        if result.returncode == 0:
            rows = json.loads(result.stdout)
            for row in rows:
                if (row.get("type") == "secret" and row.get("api_key", "").startswith("sb_secret_")
                        and "*" not in row["api_key"]):
                    return row["api_key"]
            for row in rows:
                if row.get("name") == "service_role" and row.get("api_key", "").count(".") == 2:
                    return row["api_key"]
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, AttributeError):
        pass
    raise StorageFailure("storage-login")


def _delay(header, attempt):
    try:
        # Honor Retry-After in both seconds and HTTP date form.
        if header:
            return max(0, int(header) if header.isdecimal()
                       else parsedate_to_datetime(header).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        pass
    return min(8, 0.5 * 2 ** attempt) + random.uniform(0, 0.25)


class PrivateStorage:
    """One login per project, one persistent socket per downloading thread."""
    def __init__(self, ref, owner):
        if not re.fullmatch("[a-z0-9]{20}", ref) or not isinstance(owner, UUID) or not owner.int:
            raise ValueError("Invalid private storage scope")
        self.ref = ref
        self.owner = owner
        self.root = None
        self._key = None
        self._lock = threading.RLock()
        self._local = threading.local()
        self._ctx = ssl.create_default_context()
        self._defer = 0.0
        self._refresh_at = 0.0
        self.stats = Counter()

    def bind(self, root):
        # A worker can retry requests, but one run must never switch folders.
        root = checked_root(self.owner, root)
        with self._lock:
            if self.root is not None and self.root != root:
                raise StorageFailure("storage-generation-changed")
            self.root = root

    def release(self):
        """Called after a watch iteration has joined all of its download tasks."""
        with self._lock:
            self.root = None

    @property
    def prefix(self):
        with self._lock:
            if self.root is None:
                raise StorageFailure("storage-unbound")
            return f"/storage/v1/object/authenticated/library-photos/{self.root}/"

    def _count(self, code):
        with self._lock:
            self.stats[code] += 1

    def prepare_login(self):
        """Allow a cold login to overlap the first database connection."""
        self._auth()

    def _auth(self):
        with self._lock:
            if self._key is None:
                if time.monotonic() < self._refresh_at:
                    raise StorageFailure("storage-login")
                self.stats["logins"] += 1
                self._refresh_at = time.monotonic() + 30
                self._key = _project_key(self.ref)
            return self._key

    def _connection(self):
        if not getattr(self._local, "connection", None):
            self._local.connection = HTTPSConnection(
                self.ref + ".supabase.co", timeout=40, context=self._ctx)
        return self._local.connection

    def close_thread(self):
        conn = getattr(self._local, "connection", None)
        if conn:
            conn.close()
            self._local.connection = None

    def read(self, name):
        page = is_manifest_page(name)
        if not page and not re.fullmatch(r"[0-9a-f]{32}\.jpg|(?:manifest|internal-import|recall-consent)\.json", name):
            raise StorageFailure("object-scope")
        path = self.prefix + name
        photo = name.endswith(".jpg")
        limit = OBJECT_LIMIT if photo or page or name == "manifest.json" else 65536
        kind = "photo" if photo else "control"
        for attempt in range(4):
            while True:
                with self._lock:
                    delay = self._defer - time.monotonic()
                if delay <= 0:
                    break
                time.sleep(delay)
            key = self._auth()
            headers = {"apikey": key, "Cache-Control": "no-cache, no-store"}
            if not key.startswith("sb_secret_"):
                headers["Authorization"] = "Bearer " + key
            if attempt:
                self._count(kind + "_retries")
            self._count(kind + "_attempts")
            retry = None
            status = None
            try:
                conn = self._connection()
                conn.request("GET", path + "?fresh=" + uuid4().hex, headers=headers)
                # http.client never follows a redirect to another origin.
                with conn.getresponse() as reply:
                    status = reply.status
                    retry = reply.getheader("Retry-After")
                    if status == 200:
                        size = reply.length
                        body = reply.read(limit + 1)
                        if 0 < len(body) <= limit and (size is None or size == len(body)):
                            if page:
                                try:
                                    check_manifest_page(name, body)
                                except ValueError:
                                    raise StorageFailure("page-digest") from None
                            self._count(kind + "_ok")
                            return body
                        code = "short-read" if len(body) <= limit else "oversize"
                    else:
                        code = f"http-{status}"
            except ssl.SSLCertVerificationError:
                self.close_thread()
                raise StorageFailure("certificate") from None
            except (OSError, HTTPException):
                code = "connection"
            self.close_thread()
            self._count(code)
            if status in (401, 403):
                # Key rotation: invalidate only the exact login that failed.
                with self._lock:
                    if key == self._key and time.monotonic() >= self._refresh_at:
                        self._key = None
                    elif key == self._key:
                        break
            elif status not in (408, 429, 500, 502, 503, 504) and code not in ("connection", "short-read"):
                break
            if attempt == 3:
                break
            delay = _delay(retry, attempt)
            if status == 429:
                with self._lock:
                    self._defer = max(self._defer, time.monotonic() + delay)
            else:
                time.sleep(delay)
        self._count(kind + "_failed")
        raise StorageFailure(code)
