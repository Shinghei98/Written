"""Run an isolated Disney+ browser for one manually operated desktop session."""

from __future__ import annotations

from base64 import b64encode
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import urlsplit

from disney_browser_snapshot import DISNEY_PLUS, make_snapshot, normalize_page, read_page, route, save_snapshot


WIDTH = 420
HEIGHT = 780
SESSION_TIMEOUT = 360
TRUSTED_HOSTS = {"www.disneyplus.com", "disneyplus.com"}
CONTROL_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")
FOCUS_KIND = """() => {
    let element = document.activeElement;
    while (element?.shadowRoot?.activeElement) element = element.shadowRoot.activeElement;
    if (!element || element.matches(':disabled, [readonly]')) return 'none';
    if (element.tagName === 'INPUT') {
        if (element.type === 'password') return 'password';
        return ['text', 'email', 'tel', 'url', 'search', 'number'].includes(element.type) ? 'text' : 'none';
    }
    return element.tagName === 'TEXTAREA' || element.isContentEditable ? 'text' : 'none';
}"""
FRAME_STYLE = """
input:not([type=submit]):not([type=button]), textarea, [contenteditable] {
    -webkit-text-security: disc !important;
    caret-color: transparent !important;
}
"""


class BrowserStopped(Exception):
    pass


class ChangedPage(Exception):
    pass


def trusted_document(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme == "https" and parts.netloc in TRUSTED_HOSTS:
        return parts.netloc, parts.path
    return None


def interaction(data):
    if not isinstance(data, dict):
        return None
    kind = data.get("kind")
    if kind == "tap" and set(data) == {"kind", "x", "y"}:
        x, y = data["x"], data["y"]
        if type(x) in (int, float) and type(y) in (int, float) and 0 <= x < WIDTH and 0 <= y < HEIGHT:
            return data.copy()
    elif kind == "scroll" and set(data) == {"kind", "delta"}:
        delta = data["delta"]
        if type(delta) in (int, float) and -1600 <= delta <= 1600:
            return data.copy()
    elif kind == "text" and set(data) == {"kind", "keyboard", "text"}:
        value = data["text"]
        if data["keyboard"] in ("text", "password") and isinstance(value, str) and 0 < len(value) <= 128:
            if not CONTROL_TEXT.search(value):
                return data.copy()
    elif kind == "key" and set(data) == {"kind", "key"} and data["key"] in ("Backspace", "Enter", "Tab"):
        return data.copy()
    return None


def fixture_screen(profile):
    title = "Choose profile" if profile else "Sign in"
    fields = "" if profile else """<label>Email<input type=email autocomplete=off></label>
<label>Password<input type=password autocomplete=new-password></label>"""
    action = "Test profile" if profile else "Sign in"
    return f"""<!doctype html><meta charset=utf-8>
<meta http-equiv=Content-Security-Policy content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'">
<style>
body {{ margin: 0; background: #e9eef0; color: #142739; font: 18px system-ui; }}
form {{ margin: 100px auto; width: 300px; padding: 20px; }}
h1 {{ margin: 20px 0 28px; }} label {{ display: block; margin: 12px 0; }}
input, button {{ display: block; box-sizing: border-box; width: 100%; height: 48px; font: inherit; }}
input {{ margin-top: 5px; padding: 8px; background: white; border: 1px solid #556975; }}
button {{ margin-top: 22px; border: 0; border-radius: 6px; background: #14405e; color: white; }}
</style><form><h1>{title}</h1>{fields}<button>{action}</button></form>
<script>document.forms[0].onsubmit = event => {{
    event.preventDefault(); document.documentElement.dataset.confirmed = 'yes';
}};</script>"""


class ScopedCollectionPage:
    """Validate the selected route whenever the existing collector reads it."""

    def __init__(self, page, path, stopped):
        self.page = page
        self.path = path
        self.stopped = stopped

    def evaluate(self, expression, argument):
        self.check()
        evidence = self.page.evaluate(expression, argument)
        self.check()
        return evidence

    def check(self):
        if self.stopped.is_set():
            raise BrowserStopped
        if route(self.page.url) != self.path:
            raise ChangedPage


class EmbeddedDisneyBrowser:
    def __init__(self, snapshot_path: Path, fixture: Path | None):
        self.snapshot_path = snapshot_path
        self.fixture = fixture
        self._lock = Lock()
        self._stopped = Event()
        self._wake = Event()
        self._commands = Queue(maxsize=16)
        self._thread = None
        self._state = ("waiting", None)
        self._frame = None
        self._shown = None

    def start(self):
        with self._lock:
            if self._thread is None and not self._stopped.is_set():
                self._thread = Thread(target=self._run, name="written-disney-browser", daemon=True)
                self._thread.start()

    def stop(self):
        self._stopped.set()
        self._wake.set()
        self._hide_frame()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def state(self):
        with self._lock:
            return self._state

    def frame(self):
        with self._lock:
            if self._frame is None:
                return None
            document, body = self._frame
            self._shown = (document, body["keyboard"])
            return body.copy()

    def input(self, command: dict) -> bool:
        accepted = interaction(command)
        if accepted is None:
            return False
        with self._lock:
            if self._stopped.is_set() or self._state[0] != "waiting" or self._shown is None or self._frame is None:
                return False
            document, keyboard = self._shown
            if self._frame[0] != document or (accepted["kind"] == "text" and accepted["keyboard"] != keyboard):
                return False
            try:
                self._commands.put_nowait((document, accepted))
            except Full:
                return False
            self._wake.set()
            return True

    def _hide_frame(self):
        with self._lock:
            self._frame = None
            self._shown = None
            while True:
                try:
                    self._commands.get_nowait()
                except Empty:
                    break

    def _run(self):
        try:
            if any(os.environ.get(name) not in (None, "", "0") for name in ("DEBUG", "PWDEBUG", "NODE_DEBUG", "NODE_DEBUG_NATIVE")):
                raise RuntimeError
            from playwright.sync_api import Error as BrowserError, sync_playwright

            with sync_playwright() as playwright:
                snapshot = self._operate(playwright, BrowserError)
            with self._lock:
                if not self._stopped.is_set():
                    save_snapshot(self.snapshot_path, snapshot)
                    self._state = ("ready", None)
        except BrowserStopped:
            return
        except ImportError:
            self._fail("The Disney+ desktop helper needs Playwright and Google Chrome.")
        except Exception:
            self._fail("The Disney+ desktop session could not finish. Try connecting again.")
        finally:
            self._hide_frame()

    def _fail(self, message):
        with self._lock:
            if not self._stopped.is_set():
                self._state = ("failed", message)

    def _operate(self, playwright, browser_error):
        deadline = monotonic() + SESSION_TIMEOUT
        self._check_stop()
        browser = playwright.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True, timeout=12000)
        try:
            offline = self.fixture is not None
            context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1,
                                          service_workers="block", offline=offline, accept_downloads=False)
            context.set_default_timeout(3500)

            def filter_request(request_route):
                request = request_route.request
                if offline:
                    request_route.abort()
                    return
                if request.is_navigation_request():
                    try:
                        main_frame = request.frame.parent_frame is None
                    except browser_error:
                        main_frame = True
                    if main_frame and not trusted_document(request.url):
                        request_route.abort()
                        return
                request_route.continue_()

            context.route("**/*", filter_request)
            page = context.new_page()
            page.on("popup", lambda tab: tab.close())
            page.on("framenavigated", lambda frame: self._hide_frame() if frame == page.main_frame else None)
            if offline:
                page.set_content(fixture_screen(profile=False))
            else:
                page.goto(DISNEY_PLUS.login, wait_until="domcontentloaded", timeout=12000)
            return self._interact_until_selected(page, deadline, browser_error)
        finally:
            browser.close()

    def _check_stop(self):
        if self._stopped.is_set():
            raise BrowserStopped

    def _document(self, page):
        if self.fixture is not None and page.url == "about:blank":
            return "", ""
        return trusted_document(page.url)

    def _interact_until_selected(self, page, deadline, browser_error):
        profile = False
        next_frame = 0.0
        while monotonic() < deadline:
            self._check_stop()
            self._wake.clear()
            document = self._document(page)
            if document is None:
                raise ChangedPage
            if self.fixture is not None:
                if page.evaluate("document.documentElement.dataset.confirmed === 'yes'"):
                    self._hide_frame()
                    if profile:
                        return json.loads(self.fixture.read_text(encoding="utf-8"))
                    profile = True
                    page.set_content(fixture_screen(profile=True))
                    next_frame = 0.0
            else:
                path = route(page.url)
                if path in DISNEY_PLUS.home_paths and page.locator(DISNEY_PLUS.profile_selector).first.is_visible():
                    self._hide_frame()
                    return self._capture(page, path, browser_error)

            try:
                target, command = self._commands.get_nowait()
            except Empty:
                target, command = None, None
            try:
                if target == document:
                    self._forward(page, document, command)
                if monotonic() >= next_frame:
                    self._publish_frame(page, document)
                    next_frame = monotonic() + 0.25
            except browser_error as error:
                destination = self._document(page)
                if (page.is_closed() or destination is None
                        or (destination == document and "Execution context was destroyed" not in str(error))):
                    raise
                self._hide_frame()
            self._wake.wait(0.1)
        raise TimeoutError

    def _forward(self, page, document, command):
        self._check_stop()
        if self._document(page) != document:
            return
        kind = command["kind"]
        if kind == "tap":
            page.mouse.click(command["x"], command["y"])
        elif kind == "scroll":
            page.mouse.wheel(0, command["delta"])
        else:
            keyboard = page.evaluate(FOCUS_KIND)
            if self._document(page) != document or self._stopped.is_set():
                return
            if kind == "text" and keyboard == command["keyboard"]:
                page.keyboard.press("ControlOrMeta+A")
                page.keyboard.insert_text(command["text"])
            elif kind == "key" and (command["key"] != "Backspace" or keyboard != "none"):
                page.keyboard.press(command["key"])

    def _publish_frame(self, page, document):
        self._check_stop()
        if self._document(page) != document:
            return
        keyboard = page.evaluate(FOCUS_KIND)
        image = page.screenshot(type="png", style=FRAME_STYLE, timeout=3500)
        if self._document(page) != document:
            return
        with self._lock:
            if not self._stopped.is_set():
                self._frame = (document, {"image": b64encode(image).decode("ascii"), "width": WIDTH,
                                          "height": HEIGHT, "origin": document[0], "keyboard": keyboard})

    def _capture(self, page, path, browser_error):
        home = read_page(ScopedCollectionPage(page, path, self._stopped), path)
        self._check_stop()
        saved = DISNEY_PLUS.saved_path
        try:
            page.goto(DISNEY_PLUS.origin + saved, wait_until="domcontentloaded", timeout=12000)
            watchlist = read_page(ScopedCollectionPage(page, saved, self._stopped), saved)
        except (browser_error, ChangedPage):
            watchlist = normalize_page(saved, {})
        return make_snapshot([home, watchlist])
