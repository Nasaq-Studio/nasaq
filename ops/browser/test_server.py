"""Sign in with a real Chromium to small sites that are built in different ways.

Run it in the image of the browser: see "Tests" in the README.
"""

import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import server
from playwright.sync_api import sync_playwright

FIELDS = '<input name="user" type="text"><input name="pass" type="password">'
CHECK = """const ok = () => document.querySelector("[name=user]").value === "me"
  && document.querySelector("[name=pass]").value === "right";
const enter = () => { if (ok()) document.body.innerHTML = "<h1>Welcome</h1>"; };"""
PAGES = {
    # An ordinary form, under a search box.
    "/form": f'<form><input name="q"></form><form method="post" action="/in">{FIELDS}<button>Go</button></form>',
    # No form: Enter does nothing, and there are other buttons.
    "/bare": f"""<div>{FIELDS}<button onclick="document.title='wrong'">Show</button>
      <button onclick="document.title='wrong'">Sign in with Other</button>
      <button onclick="enter()">Log in</button></div><script>{CHECK}</script>""",
    # A script checks the account and sends nothing.
    "/inside": f"""<form onsubmit="event.preventDefault(); enter()">{FIELDS}
      <input type="submit" value="Login"></form><script>{CHECK}</script>""",
    # The name first, without a form, and then the password.
    "/steps": f"""<div id="a"><input name="user" type="text"><button onclick="b.hidden=false; a.hidden=true">Next</button></div>
      <div id="b" hidden><input name="pass" type="password"><button onclick="enter()">Sign in</button></div><script>{CHECK}</script>""",
    # A slow answer: the button must not send it a second time.
    "/slow": f'<form method="post" action="/slow-in">{FIELDS}<button type="submit">Log in</button></form>',
    # An example above the real fields, which cannot be written in.
    "/example": f'<form method="post" action="/in"><input type="text" value="demo" readonly>{FIELDS}<button>Go</button></form>',
    "/late": f'<form method="post" action="/late-in">{FIELDS}<button>Go</button></form>',
    "/welcome": "<h1>Welcome</h1>",
    "/icons": """<a href="/shop/cart?x=1"><i></i></a><button aria-label="Close"></button>
      <a href="/"><img alt="Home"></a><div role="button" onclick="document.title='pressed'">Open</div>
      <div contenteditable aria-label="Reply"></div><button disabled>Pay</button>""",
    "/editor": """<form method="post" action="/in"><div contenteditable aria-label="Reply">Hello</div>
      <input type="hidden" name="text" value="Hello"><button>Send</button></form>""",
    # Empty until its script has run.
    "/drawn": "<script>setTimeout(() => document.body.innerHTML = '<h1>Welcome</h1>', 1500)</script>",
}


class Site(BaseHTTPRequestHandler):
    posts = []

    def page(self, text, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        page = PAGES.get(self.path)
        self.page(page or "", 200 if page else 404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.posts.append((self.path, parse_qs(body)))
        if self.path == "/slow-in":
            threading.Event().wait(3)
        right = parse_qs(body).get("pass") == ["right"]
        done = "/drawn" if self.path == "/late-in" else "/welcome"
        self.page(PAGES[done if right else "/form"])

    def log_message(self, *args):
        pass


class SignInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        server.PRACTICE["site.test"] = f"127.0.0.1:{cls.web.server_port}"
        cls.playwright = sync_playwright().start()

    @classmethod
    def tearDownClass(cls):
        cls.playwright.stop()
        cls.web.shutdown()
        cls.web.server_close()

    def setUp(self):
        Site.posts.clear()
        self.browser = server.Browser(self.playwright, {})
        self.addCleanup(self.browser.stop)

    def sign_in(self, login, password="right"):
        site = {"address": "http://site.test", "login": login, "hosts": []}
        self.browser.start(1, "me", password, site)
        return self.browser.look()

    def test_every_way_to_sign_in(self):
        for login in set(PAGES) - {"/welcome", "/drawn", "/icons", "/editor"}:
            with self.subTest(login):
                Site.posts.clear()
                seen = self.sign_in(login)
                self.assertIn("Welcome", seen["text"])
                self.assertNotEqual(seen["title"], "wrong")
                self.assertEqual(len(Site.posts), "method=" in PAGES[login])

    def test_a_page_drawn_by_a_script_is_read_after_it(self):
        self.sign_in("/form")
        seen = self.browser.read("/drawn", "me", "http://site.test", "/form")
        self.assertIn("Welcome", seen["text"])

    def test_controls_made_of_icons_and_scripts(self):
        self.sign_in("/form")
        self.browser._open("/icons")
        seen = self.browser.look()
        for text in (
            '[1] link "cart"',
            '[2] button "Close"',
            '[3] link "Home"',
            '[4] button "Open"',
            '[5] field "Reply" = ""',
            '[6] button "Pay" (off)',
        ):
            self.assertIn(text, seen["text"])
        self.browser.fill(seen["view"], [{"n": 5, "text": "Thanks"}])
        self.browser.click(seen["view"], 4)
        seen = self.browser.look()
        self.assertEqual(seen["title"], "pressed")
        self.assertIn('field "Reply" = "Thanks"', seen["text"])

    def test_the_owner_sees_what_an_editor_holds(self):
        self.sign_in("/form")
        self.browser._open("/editor")
        seen = self.browser.look()
        asked = self.browser.click(seen["view"], 2)
        self.assertEqual(asked["form"]["fields"], [["Reply", "Hello"]])
        self.assertEqual(len(Site.posts), 1)  # Only the sign-in.

    def test_a_wrong_password_is_reported(self):
        for login in ("/form", "/bare", "/inside"):
            with self.subTest(login), self.assertRaises(server.Failure) as caught:
                self.sign_in(login, "wrong")
            self.assertEqual(str(caught.exception), "site_login")


if __name__ == "__main__":
    unittest.main()
