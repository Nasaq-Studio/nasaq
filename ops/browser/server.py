"""The digital human's own browser. It can open one site: the practice marketplace.

Chromium resolves a single name, so no other address can be reached, by any port or
redirect. A request that changes data is dropped unless the owner approved that exact
form. Only the worker has the token, and the password is never given to a model.

A second session, number 0, only reads the pages that are watched. It is separate, so a
form that waits for the owner stays as it is.
"""

import base64
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

SITE = "http://simulator.test"
TARGET = os.getenv("SIMULATOR", "host.docker.internal:8200")
PORT = 8900
MAX_REQUEST = 4_000_000  # Files to attach come this way.
MAX_FILE = 2_000_000
MAX_TEXT = 30_000
WAIT = 10_000
WATCHING = 0  # The session that reads watched pages. Missions count from 1.
READ = (Path(__file__).parent / "page.js").read_text(encoding="utf-8")
# What a click would send, without hidden fields such as the form token.
FORM = """async (button) => {
  const form = button.form;
  if (!form || button.type !== "submit") return null;
  const method = button.getAttribute("formmethod") || form.getAttribute("method") || "get";
  if (method.toLowerCase() !== "post") return null;
  const clean = (text) => (text || "").replace(/\\s+/g, " ").trim();
  const fields = [], files = [];
  for (const e of form.elements) {
    if (!e.name || e === button || ["hidden", "submit", "button"].includes(e.type)) continue;
    if (["checkbox", "radio"].includes(e.type) && !e.checked) continue;
    const label = clean(e.labels?.[0]?.innerText) || e.name;
    let value = e.value;
    if (e.tagName === "SELECT") value = clean(e.selectedOptions[0]?.text);
    if (e.type === "password") value = "(hidden)";
    if (e.type === "file") {
      value = [...e.files].map((file) => file.name).join(", ");
      files.push(...e.files);
    }
    fields.push([label, value]);
  }
  const read = (file) => new Promise((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result.split(",")[1] ?? "");
    reader.onerror = fail;
    reader.readAsDataURL(file);
  });
  return {
    button: clean(button.innerText || button.value),
    // Read from the attributes: the properties give the page itself, or a field of
    // the form that happens to be called "action".
    sends: [
      new URL(button.getAttribute("formaction") || form.getAttribute("action") || "", location.href).href,
      button.name,
      button.value,
    ],
    valid: form.noValidate || form.checkValidity(),
    fields,
    files: await Promise.all(files.map(read)),
  };
}"""
log = logging.getLogger("browser")


class Failure(Exception):
    """The message is a code that the app understands."""


class Browser:
    def __init__(self, playwright):
        self.playwright = playwright
        self.chromium = self.page = None
        self.mission = self.account = None
        self.view = 0
        self.writing = None  # The only address that may receive data now.
        self.downloads = []

    def _guard(self, route):
        request = route.request
        if not request.url.startswith(SITE + "/"):
            return route.abort()
        if request.method not in ("GET", "HEAD"):
            if request.url != self.writing:
                return route.abort()
            self.writing = None  # Once.
        return route.continue_()

    def start(self, mission, username, password):
        """Begin with a clean profile and sign in."""
        self.stop()
        rules = f"MAP simulator.test {TARGET}, MAP * ~NOTFOUND"
        self.chromium = self.playwright.chromium.launch(
            args=[f"--host-resolver-rules={rules}", "--disable-dev-shm-usage"]
        )
        context = self.chromium.new_context(
            viewport={"width": 1100, "height": 800},
            service_workers="block",
        )
        context.set_default_timeout(WAIT)
        context.route("**/*", self._guard)
        # A page that opens another window would escape from view.
        context.on(
            "page", lambda page: page != self.page and self.page and page.close()
        )
        self.page = context.new_page()
        self.page.on("download", self.downloads.append)
        self._open("/login/")
        try:
            self.writing = self.page.url
            self.page.fill("input[name=username]", username)
            self.page.fill("input[name=password]", password)
            self.page.click("main form button")
            self.page.wait_for_load_state()
        except Error:
            raise Failure("site_login") from None
        finally:
            self.writing = None
        if "/login/" in self.page.url:
            raise Failure("site_login")
        self.mission, self.account = mission, username
        return {}

    def stop(self):
        chromium, self.chromium = self.chromium, None
        self.page = self.mission = None
        if chromium:
            chromium.close()
        return {}

    def _open(self, path):
        try:
            self.page.goto(SITE + path)
        except Error:
            raise Failure("site_down") from None

    def check(self, mission):
        if not self.page or self.mission != mission:
            raise Failure("no_session")

    def look(self):
        try:
            self.page.wait_for_load_state()
            text = self.page.evaluate(READ)
            image = self.page.screenshot(type="jpeg", quality=55, full_page=True)
            title = self.page.title()
        except Error:
            raise Failure("site_down") from None
        self.view += 1
        return {
            "view": self.view,
            "title": title[:200],
            "address": self.page.url.removeprefix(SITE)[:300],
            "text": text[:MAX_TEXT],
            "image": base64.b64encode(image).decode(),
        }

    def read(self, path, account):
        """Open one page of the site and return its text. Used by the watching session."""
        if account != self.account:
            raise Failure("no_session")  # The owner changed it in the settings.
        if not path.startswith("/"):
            raise Failure("invalid_request")
        try:
            response = self.page.goto(SITE + path)
            if urlsplit(self.page.url).path == "/login/":
                raise Failure("no_session")
            missing = response.status in (403, 404, 410)
            if missing or self.page.url != SITE + path.split("#")[0]:
                raise Failure("gone")
            if response.status >= 400:
                raise Failure("site_down")  # It may pass, such as too many visits.
            return {"text": self.page.evaluate(READ)[:MAX_TEXT]}
        except Error:
            raise Failure("site_down") from None

    def _find(self, number):
        if type(number) is not int:
            raise Failure("no_element")
        item = self.page.locator(f'[data-nasaq="{number}"]')
        if item.count() != 1:
            raise Failure("no_element")
        return item

    def fill(self, view, fields):
        if view != self.view:
            raise Failure("changed")
        try:
            for row in fields:
                item, text = self._find(row["n"]), str(row["text"])
                kind = item.evaluate("e => e.tagName === 'SELECT' ? 'select' : e.type")
                if kind == "select":
                    item.select_option(label=text)
                elif kind in ("checkbox", "radio"):
                    item.set_checked(text.lower() in ("on", "true", "yes"))
                else:
                    item.fill(text)
        except Error:
            raise Failure("not_filled") from None
        return {}

    def attach(self, view, number, files):
        """Put files in a file field. Nothing is sent until the form is."""
        if view != self.view:
            raise Failure("changed")
        item = self._find(number)
        rows = [(str(row["name"]), base64.b64decode(row["body"])) for row in files]
        try:
            if item.evaluate("e => e.type") != "file":
                raise Failure("not_filled")
            item.set_input_files(
                [
                    {
                        "name": name,
                        "mimeType": mimetypes.guess_type(name)[0] or "text/plain",
                        "buffer": body,
                    }
                    for name, body in rows
                ]
            )
        except Error:
            raise Failure("not_filled") from None
        return {}

    def _download(self, before):
        """The file that a click brought, if the page stayed where it was."""
        try:
            if not self.downloads and self.page.url == before:
                self.page.wait_for_event("download", timeout=1500)
        except Error:
            return {}
        if not self.downloads:
            return {}
        item = self.downloads[-1]
        path = item.path()
        if not path or path.stat().st_size > MAX_FILE:
            raise Failure("bad_file")
        body = base64.b64encode(path.read_bytes()).decode()
        return {"file": {"name": item.suggested_filename[:100], "body": body}}

    def click(self, view, number, approved=None):
        """Click, or describe the form first when the click would change data."""
        if view != self.view:
            raise Failure("changed")
        item = self._find(number)
        sending = False
        try:
            form = item.evaluate(FORM)
            if form:
                # What the fields hold now, so that an approval covers the content too.
                form["files"] = [
                    hashlib.sha256(base64.b64decode(body)).hexdigest()
                    for body in form["files"]
                ]
                body = json.dumps([self.page.url, form], ensure_ascii=False)
                seal = hashlib.sha256(body.encode()).hexdigest()
                if not form["valid"]:
                    raise Failure("form_incomplete")
                if approved is None:
                    return {"form": form, "seal": seal}
                if not hmac.compare_digest(seal, str(approved)):
                    raise Failure("changed")
                self.writing, sending = form["sends"][0].split("#")[0], True
            elif approved is not None:
                raise Failure("changed")
            before, self.downloads[:] = self.page.url, []
            opens = not form and item.evaluate("e => e.tagName === 'A'")
            item.click()
            self.page.wait_for_load_state()
            if opens:
                return self._download(before)
        except Error:
            # After an approved click the site may have received the form.
            raise Failure("unsure" if sending else "not_clicked") from None
        finally:
            self.writing = None
        return {}

    def back(self):
        try:
            self.page.go_back()
        except Error:
            raise Failure("not_clicked") from None
        return {}


def perform(browser, path, data):
    mission = data.get("mission")
    if path == "/start":
        return browser.start(mission, str(data["username"]), str(data["password"]))
    if path == "/stop":
        return browser.stop() if browser.mission in (mission, None) else {}
    browser.check(mission)
    if path == "/look":
        return browser.look()
    if path == "/read":
        return browser.read(str(data["path"]), str(data["account"]))
    if path == "/fill":
        return browser.fill(data["view"], data["fields"])
    if path == "/attach":
        return browser.attach(data["view"], data["n"], data["files"])
    if path == "/click":
        return browser.click(data["view"], data["n"], data.get("approved"))
    if path == "/back":
        return browser.back()
    raise Failure("invalid_request")


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def answer(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.answer(200 if self.path == "/health" else 404, {})

    def do_POST(self):
        given = self.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(given, f"Bearer {self.server.token}".encode()):
            return self.answer(401, {"error": "denied"})
        browser = self.server.browser
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 < size <= MAX_REQUEST:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if data.get("mission") == WATCHING:
                browser = self.server.watcher
            data = perform(browser, self.path, data)
            code = "ok"
        except Failure as exc:
            code = str(exc)
            data = {"error": code}
        except (ValueError, KeyError, TypeError, AttributeError):
            code = "invalid_request"
            data = {"error": code}
        except Error as exc:
            code = type(exc).__name__  # Its text could contain the page.
            browser.stop()
            data = {"error": "no_session"}
        log.info("%s %s", self.path[:20], code)
        self.answer(200, data)

    def log_message(self, *args):
        """Requests are logged above, without text."""


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    with sync_playwright() as playwright:
        # One request at a time, because there is one page.
        server = HTTPServer(("0.0.0.0", PORT), Handler)
        server.token = Path("/run/secrets/browser_token").read_text("ascii").strip()
        if len(server.token) < 20:
            raise SystemExit("Invalid browser token.")
        server.browser, server.watcher = Browser(playwright), Browser(playwright)
        log.info("Ready")
        server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
