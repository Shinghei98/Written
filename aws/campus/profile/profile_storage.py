"""HTTPS reader for one AWS profile lease. No CLI, reusable object URL or service key."""
from __future__ import annotations

import base64
from hashlib import sha256
from http.client import HTTPException
import json
import re
import ssl
import time
from uuid import UUID

from private_storage import OBJECT_LIMIT, PrivateStorage, StorageFailure, _delay

_ENDPOINT = "/functions/v1/profile-archive"
_STUDENT_ENDPOINT = "/functions/v1/student-profile-archive"
_CONTROLS = {"internal-import.json", "recall-consent.json"}


def _public_headers(ref, key):
    # Reject accidental service-role configuration. Gateway verifies signature.
    if isinstance(key, str) and re.fullmatch(r"sb_publishable_[a-zA-Z0-9_-]{12,256}", key):
        return {"apikey": key}
    if isinstance(key, str) and re.fullmatch(r"[\w-]{1,512}\.([\w-]{1,2048})\.[\w-]{1,512}", key, re.ASCII):
        try:
            payload = json.loads(base64.urlsafe_b64decode(key.split(".")[1] + "==="))
            if isinstance(payload, dict) and payload.get("role") == "anon" and payload.get("ref") == ref:
                return {"apikey": key, "Authorization": "Bearer " + key}
        except ValueError:
            pass
    raise StorageFailure("public-key-required")


def _hash(value):
    return sha256(value.encode()).hexdigest()


class ProfileStorage(PrivateStorage):
    """Share thread-local TLS sockets and folder checks, never local login discovery."""

    def __init__(self, ref: str, owner: UUID, ticket: UUID, anon_key: str, *, student: bool = False):
        super().__init__(ref, owner)
        if type(student) is not bool or not isinstance(ticket, UUID) or not ticket.int:
            raise StorageFailure("lease-scope")
        credentials = _public_headers(ref, anon_key)
        if student and "Authorization" in credentials:
            raise StorageFailure("publishable-key-required")
        self._endpoint = _STUDENT_ENDPOINT if student else _ENDPOINT
        self._headers = {**credentials, "x-written-ticket": str(ticket),
                         "Cache-Control": "no-store", "Accept-Encoding": "identity"}

    def _auth(self):
        raise StorageFailure("direct-login-disabled")

    def prepare_login(self):
        pass  # Broker credentials are checked on construction.

    def release(self):
        # One worker invocation owns one ticket. Disallow rebinding on reuse.
        self.close_thread()
        with self._lock:
            self._headers = None
            self.root = None

    def read(self, name: str, version: str | None = None) -> bytes:
        if not isinstance(name, str) or (name not in _CONTROLS and not re.fullmatch(r"[a-f0-9]{32}\.jpg", name)):
            raise StorageFailure("object-scope")
        if self._endpoint == _STUDENT_ENDPOINT and (version is None or name == "recall-consent.json"):
            raise StorageFailure("student-object-scope")
        if version is not None and (not isinstance(version, str) or not version):
            raise StorageFailure("object-version")
        with self._lock:
            if self.root is None or self._headers is None:
                raise StorageFailure("storage-unbound")
            scope = _hash(self.root + "/" + name)
            headers = {**self._headers, "x-written-file": name, "x-written-scope": scope}
        if version is not None:
            headers["x-written-version"] = _hash(version)
        limit = 65536 if name in _CONTROLS else OBJECT_LIMIT
        kind = "control" if name in _CONTROLS else "photo"
        for attempt in range(4):
            with self._lock:
                delay = self._defer - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._count(kind + "_attempts")
            retry = None
            try:
                conn = self._connection()
                conn.request("POST", self._endpoint, body=b"", headers=headers)
                with conn.getresponse() as reply:
                    if reply.status == 200:
                        size = reply.length
                        if size is not None and not 0 < size <= limit:
                            raise StorageFailure("object-size")
                        data = reply.read(limit + 1)
                        if not 0 < len(data) <= limit or (size is not None and size != len(data)):
                            raise StorageFailure("object-size")
                        if reply.getheader("x-written-sha256") != sha256(data).hexdigest():
                            raise StorageFailure("object-digest")
                        self._count(kind + "_ok")
                        return data
                    code = f"http-{reply.status}"
                    retry = reply.getheader("Retry-After")
                    if reply.status not in (408, 429, 500, 502, 503, 504):
                        raise StorageFailure(code)
            except StorageFailure:
                self.close_thread()
                raise
            except ssl.SSLCertVerificationError:
                self.close_thread()
                raise StorageFailure("certificate") from None
            except (OSError, HTTPException):
                code = "connection"
            self.close_thread()
            self._count(code)
            if attempt == 3:
                break
            delay = _delay(retry, attempt)
            if delay > 15:
                break
            self._count(kind + "_retries")
            if code == "http-429":
                with self._lock:
                    self._defer = max(self._defer, time.monotonic() + delay)
            else:
                time.sleep(delay)
        self._count(kind + "_failed")
        raise StorageFailure(code)
