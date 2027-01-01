"""The digital human's own browser. It opens the sites that the owner added, one at a time.

Each session names its site, and Chromium resolves that name and nothing else, so no
other address can be reached, by any port or redirect. A request that changes data is
dropped unless the owner approved that exact form. Only the worker has the token, and
the password is never given to a model.

A second session, number 0, only reads the pages that are watched. It is separate, so a
form that waits for the owner stays as it is. Sign-ins are kept in memory and shared by
the two, because a site may lock an account that signs in every few minutes.
"""

import base64
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

# Practice sites have a name that cannot exist on the internet, and run on this computer.
PRACTICE = dict(
    pair.split("=") for pair in os.getenv("PRACTICE", "").split(",") if "=" in pair
)
ORIGIN = re.compile(r"https://[a-z0-9.-]+(:\d+)?|http://[a-z0-9.-]+\.test")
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
PASSWORD = "input[type=password]:visible"
NAMES = (  # The surest first.
    "input[autocomplete~=username]:visible",
    "input[type=email]:visible",
    "form[method=post i] input:is([type=text], :not([type])):visible",
    "input:is([type=text], :not([type])):visible",
)
CODE = (
    "input[autocomplete=one-time-code]:visible, input[name*=otp i]:visible, "
    "input[name*=code i]:visible, input[name*=verif i]:visible"
)
CAPTCHA = "iframe[src*=captcha i], iframe[src*='challenges.cloudflare' i]"
SIGN_IN = re.compile(r"log-?in|sign-?in|auth", re.I)  # In an address.
log = logging.getLogger("browser")


class Failure(Exception):
    """The message is a code that the app understands."""


class Browser:
    def __init__(self, playwright, saved):
        self.playwright = playwright
        self.saved = saved  # Sign-ins, by site and account.
        self.chromium = self.page = None
        self.mission = self.account = self.key = None
        self.site, self.hosts = "", ()
        self.view = 0
        self.writing = None  # The only address that may receive data now.
        self.signing = False  # The window may visit the other addresses of the site.
        self.submitting = False  # The name and the password are being sent.
        self.blocked = self.outside = False
        self.replied = 0
        self.downloads = []

    def _guard(self, route):
        request = route.request
        own = request.url.startswith(self.site + "/")
        known = own or request.url.startswith(tuple(f"{host}/" for host in self.hosts))
        if not own and not (known and self.signing) and self._leaves(request):
            self.outside = True
            return route.abort("aborted")  # The page stays as it is.
        if not known:
            return route.abort()
        if request.method not in ("GET", "HEAD") and not self.submitting:
            if request.url != self.writing:
                self.blocked = self.blocked or request.resource_type != "ping"
                return route.abort()
            self.writing = None  # Once.
        return route.continue_()

    def _leaves(self, request):
        """Whether the window itself would go to another site."""
        try:
            return request.is_navigation_request() and not request.frame.parent_frame
        except Error:
            return True  # A navigation that has no frame yet.

    def start(self, mission, username, password, site):
        """Begin with an empty profile, and sign in unless the last one still holds."""
        address, login = str(site["address"]), str(site["login"])
        hosts = [str(host) for host in site["hosts"]]
        if not all(map(ORIGIN.fullmatch, [address, *hosts])) or login[:1] != "/":
            raise Failure("invalid_request")
        self.stop()
        names = {urlsplit(host).hostname for host in [address, *hosts]}
        rules = [f"MAP {name} {PRACTICE[name]}" for name in names if name in PRACTICE]
        rules += ["MAP * ~NOTFOUND"]
        rules += [f"EXCLUDE {name}" for name in names if not name.endswith(".test")]
        self.site, self.hosts, self.account = address, hosts, username
        secret = hashlib.sha256(password.encode()).hexdigest()
        key = (address, username, secret)
        self.chromium = self.playwright.chromium.launch(
            args=[
                f"--host-resolver-rules={', '.join(rules)}",
                "--disable-dev-shm-usage",
            ]
        )
        context = self.chromium.new_context(
            viewport={"width": 1100, "height": 800},
            service_workers="block",
            storage_state=self.saved.get(key),
        )
        context.set_default_timeout(WAIT)
        context.route("**/*", self._guard)
        # Data sent this way could not be shown to the owner first.
        context.route_web_socket("**/*", lambda socket: socket.close())
        # A page that opens another window would escape from view.
        context.on(
            "page", lambda page: page != self.page and self.page and page.close()
        )
        self.page = context.new_page()
        self.page.on("download", self.downloads.append)
        self.page.on("response", self._reply)
        self._open(login)
        self.signing = True
        try:
            self._sign_in(login, username, password)
        except Failure:
            self.saved.pop(key, None)
            raise
        except Error:
            self.saved.pop(key, None)
            raise Failure("site_login") from None
        finally:
            self.signing = self.submitting = False
        if not self.page.url.startswith(self.site + "/"):
            raise Failure("site_login")
        self.mission, self.key = mission, key
        self.saved[key] = context.storage_state()
        return {}

    def _reply(self, response):
        if response.request.method == "POST" and not self.replied:
            self.replied = time.monotonic()

    def _asks(self, login):
        """Whether the page wants a sign-in. None while it is still being drawn."""
        if self.page.locator(PASSWORD).count():
            return True
        path = urlsplit(self.page.url).path
        if path != urlsplit(login).path and not SIGN_IN.search(path):
            return False
        return True if self._name() else None

    def _until(self, ready):
        ends = time.monotonic() + WAIT / 1000
        while time.monotonic() < ends:
            self.page.wait_for_load_state()
            if (answer := ready()) is not None:
                return answer
            self.page.wait_for_timeout(200)
        return None

    def _name(self):
        """The field for the account, and not a search box above the form."""
        form = self.page.locator("form").filter(has=self.page.locator(PASSWORD))
        for place in (form, self.page):
            for name in NAMES:
                if (found := place.locator(name)).count():
                    return found.first
        return None

    def _sign_in(self, login, username, password):
        asks = self._until(lambda: self._asks(login))
        if asks is None:
            raise Failure("site_login")
        if not asks:
            return  # The saved one still holds.
        field = self.page.locator(PASSWORD).first
        if name := self._name():
            name.fill(username)
        self.submitting = True
        if not field.count():  # Some sites ask for the name first.
            name.press("Enter")
            field.wait_for()
        self.replied = 0
        field.fill(password)
        field.press("Enter")
        if not self._until(self._accepted):
            code = self.page.locator(CODE).count() or self.page.locator(CAPTCHA).count()
            raise Failure("site_code" if code else "site_login")

    def _accepted(self):
        if self.page.locator(PASSWORD).count():
            # Give a page that replaces itself a moment after the answer.
            waited = self.replied and time.monotonic() - self.replied > 2
            return False if waited else None
        if self.page.locator(CODE).count():
            return False
        # The form is gone before the answer comes on some sites.
        return True if self.replied else None

    def stop(self):
        chromium, self.chromium = self.chromium, None
        if chromium and self.key:
            try:
                self.saved[self.key] = self.page.context.storage_state()
            except Error:
                pass  # The earlier copy may still hold.
        self.page = self.mission = self.key = self.account = None
        if chromium:
            chromium.close()
        return {}

    def _open(self, path):
        try:
            self.page.goto(self.site + path)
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
            "address": self.page.url.removeprefix(self.site)[:300],
            "text": text[:MAX_TEXT],
            "image": base64.b64encode(image).decode(),
        }

    def read(self, path, account, address, login):
        """Open one page of the site and return its text. Used by the watching session."""
        if (account, address) != (self.account, self.site):
            raise Failure("no_session")  # The owner changed it in the settings.
        if not path.startswith("/"):
            raise Failure("invalid_request")
        try:
            response = self.page.goto(self.site + path)
            if urlsplit(self.page.url).path == urlsplit(login).path:
                raise Failure("no_session")
            missing = response.status in (403, 404, 410)
            if missing or self.page.url != self.site + path.split("#")[0]:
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
                if not form["sends"][0].startswith(self.site + "/"):
                    raise Failure("not_allowed")
                if approved is None:
                    return {"form": form, "seal": seal}
                if not hmac.compare_digest(seal, str(approved)):
                    raise Failure("changed")
                self.writing, sending = form["sends"][0].split("#")[0], True
            elif approved is not None:
                raise Failure("changed")
            before, self.downloads[:] = self.page.url, []
            self.blocked = self.outside = False
            opens = not form and item.evaluate("e => e.tagName === 'A'")
            item.click()
            self.page.wait_for_load_state()
            if not opens:
                self.page.wait_for_timeout(300)  # A script may send it a little later.
            sent = sending and self.writing is None
            if self.outside and not sent and self.page.url == before:
                raise Failure("outside")
            if self.blocked and not sent and self.page.url == before:
                raise Failure("not_allowed")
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
        return browser.start(
            mission, str(data["username"]), str(data["password"]), data["site"]
        )
    if path == "/stop":
        return browser.stop() if browser.mission in (mission, None) else {}
    browser.check(mission)
    if path == "/look":
        return browser.look()
    if path == "/read":
        return browser.read(
            *(str(data[name]) for name in ("path", "account", "address", "login"))
        )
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
        saved = {}
        # One request at a time, because there is one page.
        server = HTTPServer(("0.0.0.0", PORT), Handler)
        server.token = Path("/run/secrets/browser_token").read_text("ascii").strip()
        if len(server.token) < 20:
            raise SystemExit("Invalid browser token.")
        server.browser, server.watcher = (Browser(playwright, saved) for _ in range(2))
        log.info("Ready")
        server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
