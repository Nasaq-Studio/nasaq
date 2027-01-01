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
from email import message_from_bytes
from html import unescape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, unquote_plus, urlsplit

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
  const fields = [], files = [], hidden = [];
  for (const e of form.elements) {
    if (!/^(INPUT|SELECT|TEXTAREA|BUTTON)$/.test(e.tagName)) continue;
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
  // An editor that is not a field: a script copies its text into a hidden one.
  const editors = [];
  for (const e of form.querySelectorAll("[contenteditable]")) {
    const text = e.isContentEditable && e.checkVisibility() && e.innerText.trim();
    if (!text) continue;
    fields.push([clean(e.ariaLabel || e.dataset.placeholder) || "text", text]);
    editors.push(text);
  }
  // Something written that the page does not show. A token has no spaces.
  for (const e of form.elements) {
    if (e.type === "hidden" && e.name && /\\S\\s+\\S/.test(e.value)) hidden.push([e.name, e.value]);
  }
  const read = (file) => new Promise((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result.split(",")[1] ?? "");
    reader.onerror = fail;
    reader.readAsDataURL(file);
  });
  return {
    button: clean(button.innerText || button.value || button.ariaLabel || button.title),
    // Read from the attributes: the properties give the page itself, or a field of
    // the form that happens to be called "action".
    sends: [
      new URL(button.getAttribute("formaction") || form.getAttribute("action") || "", location.href).href,
      button.name,
      button.value,
    ],
    valid: form.noValidate || form.checkValidity(),
    fields,
    editors,
    hidden,
    values: [...form.elements].map((e) => String(e.value ?? "")),
    charset: document.characterSet,
    files: await Promise.all(files.map(read)),
  };
}"""
# The button that sends a sign-in. It belongs to the form of the field, or to no form at all.
# Its words tell which one it is, so "Forgot password?" and "Sign in with ..." do not count.
BUTTON = """(field) => {
  const shown = (e) => e.checkVisibility({ visibilityProperty: true }) && !e.disabled;
  const words = (e) => String(e.innerText || e.ariaLabel || e.value || "").replace(/\\s+/g, " ").trim();
  const surely = /^(log ?-?in|log ?-?on|sign ?-?in|(تسجيل )?(ال)?دخول)$/i;
  const says = /^(log ?-?in|log ?-?on|sign ?-?in|submit|continue|next|enter|(تسجيل )?(ال)?دخول|متابعة|التالي|استمرار)$/i;
  const all = (box) => [...box.querySelectorAll("button, input[type=submit], input[type=button], [role=button]")].filter(
    (e) => shown(e) && field.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING);
  if (field.form) {
    const own = all(field.form).filter((e) => !e.form || e.form === field.form);
    return own.find((e) => says.test(words(e)))
      || own.find((e) => e.type === "submit" && e.hasAttribute("type")) || null;
  }
  // Far from the field, a word such as "Continue" may belong to something else.
  let far = 0;
  for (let box = field.parentElement; box && box !== document.documentElement; box = box.parentElement) {
    const word = ++far > 4 || box === document.body ? surely : says;
    const found = all(box).filter((e) => !e.form && word.test(words(e)));
    if (found.length) return found.length === 1 ? found[0] : null;
  }
  return null;
}"""
PASSWORD = "input[type=password]:visible"
NAMES = (  # The surest first.
    "input[autocomplete~=username]:visible",
    "input[type=email]:visible",
    "form[method=post i] input:is([type=text], :not([type])):not([readonly]):visible",
    "input:is([type=text], :not([type])):not([readonly]):visible",
)
CODE = (
    "input[autocomplete=one-time-code]:visible, input[name*=otp i]:visible, "
    "input[name*=verif i]:visible, input[name*=code i]:not([name*=zip i], "
    "[name*=post i], [name*=promo i], [name*=coupon i], [name*=country i]):visible"
)
CAPTCHA = "iframe[src*=captcha i], iframe[src*='challenges.cloudflare' i]"
SIGN_IN = re.compile(r"log-?in|sign-?in|auth", re.I)  # In an address.
SIGN_OUT = re.compile(r"^\s*(log ?-?out|sign ?-?out|(تسجيل )?(ال)?خروج)\s*$", re.I)
REFUSED = re.compile(r"lock|error|denied|fail|suspend|blocked|verif|challenge", re.I)
WAITS = re.compile(r"^\s*(loading|please wait|جار[يٍ]?\s|لحظة)", re.I)
SECRET = re.compile(  # Names of values that are not for a model.
    r"csrf|xsrf|passw|secret|nonce|(^|[._])(access|auth|id|refresh)?_?token$", re.I
)
STEP = {"operationName", "action", "method", "op", "type"}  # They say what it does.
QUERY = re.compile(r"\s*(query\b[^{]*|fragment\b[^{]*)?\{", re.I)
WRITES = re.compile(r"\b(mutation|subscription)\b", re.I)
MAX_FIELDS = 100
MAX_SENT = 20_000  # Characters that a script sends and the owner can still read.
log = logging.getLogger("browser")


class Failure(Exception):
    """The message is a code that the app understands."""


def flat(value, name, rows):
    """Every value of a JSON body with its place, so that nothing in it is unseen."""
    if len(rows) > MAX_FIELDS:
        raise Failure("not_allowed")
    if isinstance(value, dict) and value:
        for key, item in value.items():
            flat(item, f"{name}.{key}".strip("."), rows)
    elif isinstance(value, list) and value:
        for number, item in enumerate(value, 1):
            flat(item, f"{name}.{number}".strip("."), rows)
    else:
        rows.append([name or "-", value if type(value) is str else json.dumps(value)])
    return rows


def once(pairs):
    """Refuse a name that is there twice, because only one of them would be shown."""
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def body_of(request):
    """What a script sends, as names and values. Only text can be shown."""
    try:
        raw = request.post_data_buffer or b""
        if len(raw) > MAX_SENT:
            raise Failure("not_allowed")
        text, kind = raw.decode(), request.headers.get("content-type", "")
        if not text:
            return []
        if "json" in kind or text[0] in "{[":
            return flat(json.loads(text, object_pairs_hook=once), "", [])
        if "x-www-form-urlencoded" in kind:
            return [list(row) for row in parse_qsl(text, True, True)]
    except (ValueError, RecursionError):
        pass
    raise Failure("not_allowed")


def squeeze(text):
    """The words alone, because an editor sends them with tags."""
    return re.sub(r"\s+", "", unescape(re.sub(r"<[^>]*>", "", text)))


def carries(request, form):
    """Whether a form sends the words that the owner saw: all of them, and no others."""
    try:
        raw, kind = request.post_data_buffer or b"", request.headers["content-type"]
        if kind.startswith("multipart/"):
            whole = message_from_bytes(f"Content-Type: {kind}\r\n\r\n".encode() + raw)
            sent = [
                part.get_payload(decode=True).decode(form["charset"])
                for part in whole.get_payload()
                if part.get_filename() is None
            ]
        else:
            rows = parse_qsl(raw.decode(), True, encoding=form["charset"])
            sent = [value for _, value in rows]
    except (Error, KeyError, ValueError, LookupError, AttributeError):
        return False
    seen = {squeeze(text) for text in [*form["values"], *form["editors"]]}
    return all(squeeze(text) in map(squeeze, sent) for text in form["editors"]) and all(
        squeeze(text) in seen for text in sent if re.search(r"\S\s+\S", text)
    )


def only_reads(request):
    """A GraphQL query reads, although it is sent like something that writes."""
    try:
        data = json.loads(request.post_data or "")
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            text = row["query"]
            if row.keys() - {"query", "variables", "operationName", "extensions"}:
                return False
            if not QUERY.match(text) or WRITES.search(text):
                return False
        return bool(rows)
    except (ValueError, KeyError, TypeError, AttributeError, Error):
        return False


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
        self.sent = False  # Something left while signing in.
        self.password = ""  # Only while signing in.
        self.shown = None  # What the approved form may carry.
        self.gone = None  # When the form of the sign-in disappeared.
        self.code = ""  # Never shown in a page afterwards.
        self.code_for = None  # The mission whose sign-in waits for a code, and its key.
        self.clicking = False
        self.held = []  # What a script wants to send, until the owner decides.
        self.seal = ""
        self.ended = {}  # Requests that got an answer, or never will.
        self.loading = set()  # Data that the page still waits for.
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
        if self.password and self._tells(request.url):
            return route.abort()  # An address is kept in histories and logs.
        if request.method not in ("GET", "HEAD") and not self.submitting:
            if own and request.method == "POST" and only_reads(request):
                return route.continue_()
            if (
                own
                and (self.clicking or self.writing)
                and request.resource_type in ("fetch", "xhr")
            ):
                return self.held.append(route)
            if request.url != self.writing:
                self.blocked = self.blocked or request.resource_type != "ping"
                return route.abort()
            if not carries(request, self.shown):
                self.blocked = True
                return route.abort("aborted")  # The page stays as it is.
            self.writing = None  # Once.
        if self.submitting and request.method == "POST":
            self.sent = True
        return route.continue_()

    def _tells(self, url):
        """Whether an address has the password in it."""
        parts = urlsplit(url)
        rest = f"{parts.query}&{parts.fragment}"
        if len(self.password) > 5:
            return self.password in unquote_plus(rest) or self.password in unquote(rest)
        return any(value == self.password for _, value in parse_qsl(rest, True))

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
        self.page.on("request", self._begin)
        self.page.on("response", self._reply)
        self.page.on("requestfinished", lambda request: self._end(request, True))
        self.page.on("requestfailed", lambda request: self._end(request, False))
        self._open(login)
        self.signing = True
        try:
            self._sign_in(login, username, password)
        except Failure as exc:
            self.saved.pop(key, None)
            if str(exc) == "site_code":
                self.code_for = (mission, key)  # The page stays open for it.
            raise
        except Error:
            self.saved.pop(key, None)
            raise Failure("site_login") from None
        finally:
            self.signing = self.submitting = False
            self.password = ""
        return self._signed(mission, key)

    def _signed(self, mission, key):
        if not self.page.url.startswith(self.site + "/"):
            raise Failure("site_login")
        self.mission, self.key, self.code_for = mission, key, None
        self.saved[key] = self.page.context.storage_state()
        return {}

    def enter(self, mission, code):
        """Finish a sign-in with the code that the owner gave."""
        if not self.page or not self.code_for or self.code_for[0] != mission:
            raise Failure("no_session")
        key = self.code_for[1]
        self.signing = self.submitting = True
        self.replied, self.sent = 0, False
        try:
            # Typed, because some sites have one box for each digit.
            self.page.locator(CODE).first.press_sequentially(code, delay=30)
            self.page.wait_for_timeout(500)
            if not self.sent and self.page.locator(CODE).count():
                self.page.locator(CODE).last.press("Enter")  # Some send it at once.
            if not self._until(self._code_accepted):
                raise Failure("site_code")
            self.code = code
            if code in self.page.url or code in self.page.content():
                self._open("/")  # A picture of it would reach the model.
        except Error:
            raise Failure("site_code") from None
        finally:
            self.signing = self.submitting = False
        return self._signed(mission, key)

    def _code_accepted(self):
        if self.page.locator(f"{CODE}, {PASSWORD}").count():
            waited = self.replied and time.monotonic() - self.replied > 2
            return False if waited else None
        return True if self.replied else None

    def _begin(self, request):
        if request.resource_type in ("fetch", "xhr"):
            self.loading.add(request)

    def _end(self, request, answered):
        self.loading.discard(request)
        if any(request == route.request for route in self.held):
            self.ended[request] = answered

    def _drop(self):
        """The owner did not approve what was held, so it is never sent."""
        held, self.held, self.seal, self.ended = self.held, [], "", {}
        for route in held:
            try:
                route.abort()
            except Error:
                pass  # The page gave up on it.

    def _describe(self, name):
        """Show what a script wants to send, and where, as if it were a form."""
        fields, parts, whole, known = [], [], [], True
        for route in self.held:
            request = route.request
            rows = body_of(request)
            parts_of = urlsplit(request.url)
            step = " ".join(v for k, v in rows if k in STEP)
            if any(k.split(".")[-1] == "query" for k, v in rows) and not step:
                known = False  # A later one could do something else.
            parts.append(f"{request.method} {parts_of.path} {step}".strip())
            query = f"?{parts_of.query}" if parts_of.query else ""
            fields.append([request.method, f"{parts_of.path}{query}"])
            whole.append([request.method, request.url, request.post_data])
            fields += [[k, "(hidden)" if SECRET.search(k) else v] for k, v in rows]
        if sum(len(k) + len(v) for k, v in fields) > MAX_SENT:
            raise Failure("not_allowed")
        text = json.dumps([self.page.url, name, whole], ensure_ascii=False)
        self.seal = hashlib.sha256(text.encode()).hexdigest()
        first = self.held[0].request.url
        form = {
            "button": name,
            "sends": [first, "script", "; ".join(parts) if known else ""],
        }
        form |= {"valid": True, "fields": fields, "files": []}
        return {"form": form, "seal": self.seal}

    def _release(self, approved):
        """Send what was held, byte for byte as the owner saw it."""
        if not hmac.compare_digest(self.seal, str(approved)) or self.ended:
            self._drop()  # Something else, or the page stopped waiting.
            raise Failure("changed")
        held = [route.request for route in self.held]
        try:
            for route in self.held:
                route.continue_()
            ends = time.monotonic() + WAIT / 1000
            while len(self.ended) < len(held) and time.monotonic() < ends:
                self.page.wait_for_timeout(100)
            fine = [self.ended.get(r) and r.response().status < 400 for r in held]
            if not all(fine):
                raise Failure("unsure")
            self.page.wait_for_load_state()
            self.page.wait_for_timeout(300)
        except Error:
            raise Failure("unsure") from None
        finally:
            self.held, self.seal, self.ended = [], "", {}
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
        self.password = password
        if name := self._name():
            name.fill(username)
        self.submitting = True
        if not self.page.locator(PASSWORD).count():  # Some ask for the name first.
            self._submit(name)
            self.page.locator(PASSWORD).first.wait_for()
        field = self._password()
        self.replied = 0
        field.fill(password)
        self._submit(field)
        if not self._until(self._accepted):
            if self.page.locator(CODE).count():
                raise Failure("site_code")
            robot = self.page.locator(CAPTCHA).count()
            raise Failure("site_captcha" if robot else "site_login")

    def _password(self):
        """The field of the sign-in, and not one of a registration beside it."""
        every = self.page.locator(PASSWORD).all()
        old = [
            field
            for field in every
            if field.evaluate(
                """(e) => e.autocomplete !== "new-password"
                && (!e.form || e.form.querySelectorAll("input[type=password]").length === 1)"""
            )
        ]
        return (old or every)[0]

    def _submit(self, field):
        """Once: with the button if it is clear which one, or else with Enter."""
        self.sent, self.gone, self.before = False, None, self.page.url
        self.page.wait_for_timeout(300)  # Some turn the button on after the writing.
        button = field.evaluate_handle(BUTTON).as_element()
        if not button:
            return field.press("Enter")
        try:
            button.click(trial=True, timeout=2000)
        except Error:
            return field.press("Enter")  # Something covers it.
        button.click()

    def _accepted(self):
        if self.page.locator(PASSWORD).count():
            self.gone = None
            # Give a page that replaces itself a moment after the answer.
            waited = self.replied and time.monotonic() - self.replied > 2
            return False if waited else None
        if self.page.locator(CODE).count():
            return False
        # The form is gone before the answer comes on some sites.
        if self.replied:
            return True
        # Others check the account inside the page and send nothing. Then a form that is
        # gone is not enough: it may have made room for an error.
        self.gone = self.gone or time.monotonic()
        if self.sent or time.monotonic() - self.gone < 3:
            return None
        if self.page.locator(CAPTCHA).count():
            return False
        url = self.page.url
        moved = url != self.before and not SIGN_IN.search(url.removeprefix(self.site))
        if moved and not REFUSED.search(url):
            return True
        leave = self.page.get_by_text(SIGN_OUT).all()
        return any(link.is_visible() for link in leave) or None

    def stop(self):
        chromium, self.chromium = self.chromium, None
        if chromium and self.key:
            try:
                self.saved[self.key] = self.page.context.storage_state()
            except Error:
                pass  # The earlier copy may still hold.
        self.page = self.mission = self.key = self.account = self.code_for = None
        self.code = ""
        self.held, self.seal, self.ended = [], "", {}
        self.loading = set()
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

    def _settle(self):
        """Wait while a script still draws the page, but not for one that never rests."""
        self.page.wait_for_load_state()
        ends, before, calm = time.monotonic() + WAIT / 2000, None, 0
        while time.monotonic() < ends and calm < 4:
            text = self.page.evaluate("document.body?.innerText.trim() ?? ''")
            waits = not text or text != before or self.loading or WAITS.match(text)
            calm = 0 if waits else calm + 1
            before = text
            self.page.wait_for_timeout(200)

    def look(self):
        self._drop()
        try:
            self._settle()
            text = self.page.evaluate(READ)
            image = self.page.screenshot(type="jpeg", quality=55, full_page=True)
            title = self.page.title()
        except Error:
            raise Failure("site_down") from None
        self.view += 1
        address = self.page.url.removeprefix(self.site)
        if self.code:
            hidden = (t.replace(self.code, "(hidden)") for t in (title, address, text))
            title, address, text = hidden
        return {
            "view": self.view,
            "title": title[:200],
            "address": address[:300],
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
            self._settle()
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

    def _hide(self, asked):
        """The sign-in code is never shown. What is sent stays as it was."""
        if self.code:
            form = asked["form"]
            form["button"] = form["button"].replace(self.code, "(hidden)")
            for row in form["fields"]:
                row[:] = [text.replace(self.code, "(hidden)") for text in row]
        return asked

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
        if self.held and approved is not None:
            return self._release(approved)
        self._drop()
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
                self.shown = {
                    name: form.pop(name) for name in ("editors", "values", "charset")
                }
                form["fields"] += [
                    [name, "(hidden)" if SECRET.search(name) else value]
                    for name, value in form.pop("hidden")
                ]
                if not form["valid"]:
                    raise Failure("form_incomplete")
                if not form["sends"][0].startswith(self.site + "/"):
                    raise Failure("not_allowed")
                if approved is None:
                    return self._hide({"form": form, "seal": seal})
                if not hmac.compare_digest(seal, str(approved)):
                    raise Failure("changed")
                self.writing, sending = form["sends"][0].split("#")[0], True
            elif approved is not None:
                raise Failure("changed")
            before, self.downloads[:] = self.page.url, []
            self.blocked = self.outside = False
            opens = not form and item.evaluate("e => e.tagName === 'A' && !!e.href")
            name = item.evaluate(
                "e => String(e.innerText || (e.tagName === 'LI' ? '' : e.value) || e.ariaLabel || e.title || '')"
            )
            self.clicking = not form
            item.click()
            self.page.wait_for_load_state()
            if not opens:
                self.page.wait_for_timeout(300)  # A script may send it a little later.
            self.clicking = False
            if self.held:
                if not opens or self.page.url == before:
                    return self._hide(self._describe(" ".join(name.split())[:200]))
                self._drop()  # A link that opened its page. It only counts visits.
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
            self.writing, self.clicking, self.shown = None, False, None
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
    if path == "/code":
        return browser.enter(mission, str(data["code"]))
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
