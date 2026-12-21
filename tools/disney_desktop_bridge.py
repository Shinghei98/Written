#!/usr/bin/env python3
"""Serve one private Disney+ desktop snapshot to Written over HTTPS."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import shutil
import signal
import ssl
import sys
import tempfile
from threading import Lock, Timer
import uuid


WORKTREE = Path(__file__).resolve().parent.parent
SESSION_ID = r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
SESSION_PATH = re.compile(r"/session/" + SESSION_ID)
INPUT_PATH = re.compile(r"/session/" + SESSION_ID + r"/input")
TOKEN_PATTERN = re.compile(rb"[A-Za-z0-9_-]{32,128}")
SESSION_LIFETIME = 8 * 60


def bearer_token(path):
    path = path.resolve(strict=True)
    enclosing_repositories = [root for root in WORKTREE.parents if (root / ".git").exists()]
    if any(path.is_relative_to(root) for root in (WORKTREE, *enclosing_repositories)):
        raise ValueError("The token file must be outside the repository.")
    with path.open("rb") as file:
        token = file.read(130).removesuffix(b"\n")
    if not TOKEN_PATTERN.fullmatch(token):
        raise ValueError("The token file must contain one URL-safe bearer token between 32 and 128 characters.")
    return token


def snapshot_object(path):
    with path.open(encoding="utf-8") as file:
        snapshot = json.load(file)
    if not isinstance(snapshot, dict) or (
        snapshot.get("schema") != "written-disney-browser-snapshot-v1"
        or snapshot.get("source") != "disney_plus"
        or snapshot.get("coverage") != "partial"
        or snapshot.get("history_scope") != "visible_activity_collections"
        or not isinstance(snapshot.get("captured_at"), str)
        or not isinstance(snapshot.get("pages"), list) or not snapshot["pages"]
    ):
        raise ValueError("Invalid Disney+ snapshot")
    return snapshot


@dataclass
class Session:
    id: str
    directory: tempfile.TemporaryDirectory
    file: Path
    timer: Timer
    browser: object = None
    error: str | None = None


class DesktopBridge:
    def __init__(self, source_file, create_browser=None):
        self.source_file = source_file
        self.create_browser = create_browser
        self.session = None
        self.lock = Lock()

    def start(self):
        with self.lock:
            if self.session is not None:
                return None
            identifier = str(uuid.uuid4())
            directory = tempfile.TemporaryDirectory(prefix="written-disney-bridge-")
            file = Path(directory.name) / "snapshot.json"
            timer = Timer(SESSION_LIFETIME, self.remove, args=(identifier,))
            timer.daemon = True
            session = Session(identifier, directory, file, timer)
            try:
                if self.source_file is not None:
                    shutil.copyfile(self.source_file, file)
                    file.chmod(0o600)
                else:
                    session.browser = self.create_browser(file)
                    session.browser.start()
            except OSError:
                session.error = "Could not start the desktop snapshot."
            self.session = session
            timer.start()
            return identifier

    def status(self, identifier):
        with self.lock:
            session = self.session
            if session is None or session.id != identifier:
                return None
            if session.browser is not None:
                state, message = session.browser.state()
                if state == "waiting":
                    return {"status": "waiting", "frame": session.browser.frame()}
                if state == "failed":
                    session.error = message or "Disney+ desktop capture did not finish."
            if not session.error:
                try:
                    return {"status": "ready", "snapshot": snapshot_object(session.file)}
                except (OSError, ValueError):
                    session.error = "The desktop snapshot could not be read."
            return {"status": "failed", "message": session.error}

    def input(self, identifier, command):
        with self.lock:
            session = self.session
            if session is None or session.id != identifier:
                return None
            return session.browser is not None and session.browser.input(command)

    def remove(self, identifier=None):
        with self.lock:
            session = self.session
            if session is None or (identifier is not None and session.id != identifier):
                return False
            session.timer.cancel()
            try:
                if session.browser is not None:
                    session.browser.stop()
            finally:
                self.session = None
                session.directory.cleanup()
            return True


class HTTPSBridgeServer(ThreadingHTTPServer):
    def __init__(self, address, bridge, token, tls):
        super().__init__(address, SnapshotHandler)
        self.bridge = bridge
        self.token = token
        self.socket = tls.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)

    def handle_error(self, request, client_address):
        pass  # Do not log request contents or addresses.


class SnapshotHandler(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, format, *args):
        pass  # Request lines, paths and headers are private.

    def reply(self, status, value=None):
        body = json.dumps(value, separators=(",", ":")).encode() if value is not None else b""
        self.send_response(status)
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        if body:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def authorized(self):
        headers = self.headers.get_all("Authorization", [])
        scheme, _, token = (headers[0] if len(headers) == 1 else "").partition(" ")
        if scheme.lower() == "bearer" and secrets.compare_digest(token.encode("latin-1"), self.server.token):
            return True
        self.reply(401, {"status": "failed", "message": "Desktop bridge authorization required."})
        return False

    def not_found(self):
        self.reply(404, {"status": "failed", "message": "Desktop session not found."})

    def do_POST(self):
        if not self.authorized():
            return
        match = INPUT_PATH.fullmatch(self.path)
        if match:
            self.post_input(match[1])
            return
        if self.path != "/session":
            self.not_found()
            return
        if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
            self.reply(400, {"status": "failed", "message": "Session start does not take a request body."})
            return
        try:
            identifier = self.server.bridge.start()
        except OSError:
            self.reply(503, {"status": "failed", "message": "Could not start a desktop session."})
            return
        if identifier is None:
            self.reply(409, {"status": "failed", "message": "A desktop session is already active."})
        else:
            self.reply(201, {"id": identifier})

    def post_input(self, identifier):
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0])
                or not 0 < int(lengths[0]) <= 8192 or self.headers.get("Transfer-Encoding")
                or self.headers.get_content_type() != "application/json"):
            self.reply(400)
            return
        try:
            command = json.loads(self.rfile.read(int(lengths[0])))
        except (UnicodeError, ValueError):
            self.reply(400)
            return
        if not isinstance(command, dict):
            self.reply(400)
            return
        accepted = self.server.bridge.input(identifier, command)
        if accepted is None:
            self.not_found()
        else:
            self.reply(204 if accepted else 409)

    def do_GET(self):
        if not self.authorized():
            return
        match = SESSION_PATH.fullmatch(self.path)
        result = self.server.bridge.status(match[1]) if match else None
        if result is None:
            self.not_found()
        else:
            self.reply(200, result)

    def do_DELETE(self):
        if not self.authorized():
            return
        match = SESSION_PATH.fullmatch(self.path)
        if match and self.server.bridge.remove(match[1]):
            self.reply(204)
        else:
            self.not_found()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--cert", type=Path, required=True, help="PEM TLS certificate chain")
    parser.add_argument("--key", type=Path, required=True, help="PEM TLS private key")
    parser.add_argument("--token-file", type=Path, required=True, help="Bearer token file outside the repository")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot", type=Path, help="Previously exported Disney+ snapshot JSON")
    mode.add_argument("--browser-fixture", type=Path, help="Network-isolated test browser and snapshot JSON")
    mode.add_argument("--authorized-browser-capture", action="store_true",
                      help="Run the in-app desktop browser only with permission for live collection")
    args = parser.parse_args()

    try:
        token = bearer_token(args.token_file)
    except (OSError, ValueError):
        parser.exit(2, "Could not read a valid bearer token file outside the repository.\n")
    create_browser = None
    if args.snapshot is None:
        from disney_desktop_browser import EmbeddedDisneyBrowser

        create_browser = lambda file: EmbeddedDisneyBrowser(file, args.browser_fixture)
    bridge = DesktopBridge(args.snapshot, create_browser)
    try:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(args.cert, args.key)
        with HTTPSBridgeServer((args.host, args.port), bridge, token, tls) as server:
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, OverflowError):
        parser.exit(2, "Could not start HTTPS on the requested address with this certificate.\n")
    finally:
        bridge.remove()


if __name__ == "__main__":
    main()
