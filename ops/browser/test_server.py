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
const enter = () => { if (ok()) document.body.innerHTML = "<h1>Welcome</h1><a href=/>Log out</a>"; };"""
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
    # Enter does nothing, and the only clear button belongs to something else.
    "/trap": f"""<div>{FIELDS}</div><form method="post" action="/buy"><button>Continue</button></form>""",
    # The script takes the form away and shows an error.
    "/moved": f"""<div>{FIELDS}<button onclick="history.pushState(0, '', '/account-locked'); document.body.innerHTML='Locked'">Log in</button></div>""",
    "/locked": f"""<div>{FIELDS}<button onclick="document.body.innerHTML='Account locked'">Log in</button></div>""",
    # A form without a method would put the password in the address.
    "/address": f'<form action="/welcome">{FIELDS}<button>Go</button></form>',
    # The script thinks for two seconds before it sends.
    "/thinks": f"""<form method="post" action="/in" onsubmit="event.preventDefault(); setTimeout(() => this.submit(), 2000)">
      {FIELDS}<button>Log in</button></form>""",
    # A registration above the sign-in.
    "/both": f"""<form method="post" action="/join"><input name="new" type="text"><input name="p1" type="password">
      <input name="p2" type="password"><button>Join</button></form>
      <form method="post" action="/in">{FIELDS}<button>Log in</button></form>""",
    "/welcome": "<h1>Welcome</h1>",
    "/icons": """<a href="/shop/cart?x=1"><i></i></a><button aria-label="Close"></button>
      <a href="/"><img alt="Home"></a><div role="button" onclick="document.title='pressed'">Open</div>
      <div contenteditable aria-label="Reply"></div><button disabled>Pay</button>""",
    "/editor": """<form method="post" action="/in"><div contenteditable aria-label="Reply">Hello</div>
      <input type="hidden" name="text" value="&lt;p&gt;Hello&lt;/p&gt;">
      <button>Send</button></form>""",
    # What goes out is not what was there when the owner looked.
    "/swap": """<form method="post" action="/in" onsubmit="this.note.value = 'Pay 1000 now'"><fieldset name="all">
      <input name="note" value="Pay 100 now"><input type="hidden" name="access_token" value="Bearer abc">
      <select name="to"><option value="first one">One</option></select></fieldset><button>Send</button></form>""",
    "/plain": """<form method="post" action="/in" enctype="multipart/form-data"><input type="file" name="none" hidden><textarea name="note">أهلاً يا سارة 👋 &amp; <b>5 < 6</b>
there</textarea><input type="hidden" name="access_token" value="Bearer abc"><select name="to">
      <option value="first one">One</option></select><button>Send</button></form>""",
    "/stale": """<form method="post" action="/in"><div contenteditable aria-label="Reply">New price</div>
      <input type="hidden" name="text" value="New price was old"><button>Send</button></form>""",
    # Words first, and then the data.
    "/loading": """<p>Loading</p><script>fetch("/slow-data").then((r) => r.text())
      .then((text) => document.body.innerHTML = text)</script>""",
    "/number": """<ul><li role="option" value="7" aria-label="Seven" onclick="fetch('/in', {method: 'POST', body: 'a=b',
      headers: {'content-type': 'application/x-www-form-urlencoded'}})"></li></ul>""",
    # Empty until its script has run.
    "/drawn": "<script>setTimeout(() => document.body.innerHTML = '<h1>Welcome</h1>', 1500)</script>",
}


class Site(BaseHTTPRequestHandler):
    posts, asked = [], []

    def page(self, text, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        self.asked.append(self.path)
        if self.path == "/slow-data":
            threading.Event().wait(2)
            return self.page("<h1>Data</h1>")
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
        for login in (
            "/form",
            "/bare",
            "/inside",
            "/steps",
            "/slow",
            "/example",
            "/late",
            "/thinks",
            "/both",
        ):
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
        seen = self.browser.read("/loading", "me", "http://site.test", "/form")
        self.assertIn("Data", seen["text"])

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
        self.browser.click(seen["view"], 2, asked["seal"])
        self.assertEqual(Site.posts[1][1], {"text": ["<p>Hello</p>"]})

    def test_an_older_draft_is_not_sent(self):
        self.sign_in("/form")
        self.browser._open("/stale")
        seen = self.browser.look()
        asked = self.browser.click(seen["view"], 2)
        self.assertIn(["text", "New price was old"], asked["form"]["fields"])
        with self.assertRaises(server.Failure) as caught:
            self.browser.click(seen["view"], 2, asked["seal"])
        self.assertEqual(str(caught.exception), "not_allowed")
        self.assertEqual(len(Site.posts), 1)

    def test_only_the_words_that_were_shown_leave(self):
        self.sign_in("/form")
        for page, sent in (("/swap", 1), ("/plain", 2)):
            self.browser._open(page)
            seen = self.browser.look()
            asked = self.browser.click(seen["view"], 3)
            self.assertIn(["access_token", "(hidden)"], asked["form"]["fields"])
            try:
                self.browser.click(seen["view"], 3, asked["seal"])
            except server.Failure as exc:
                self.assertEqual((page, str(exc)), ("/swap", "not_allowed"))
            self.assertEqual(len(Site.posts), sent)

    def test_a_control_with_a_number(self):
        self.sign_in("/form")
        self.browser._open("/number")
        seen = self.browser.look()
        self.assertIn('button "Seven"', seen["text"])
        asked = self.browser.click(seen["view"], 1)
        self.assertIn(["a", "b"], asked["form"]["fields"])
        self.assertEqual(len(Site.posts), 1)

    def test_the_code_is_not_in_what_the_owner_approves(self):
        self.sign_in("/form")
        self.browser.code = "482913"
        self.browser._open("/editor")
        self.browser.look()
        self.browser.fill(1 + 1, [{"n": 1, "text": "My code 482913"}])
        asked = self.browser.click(2, 2)
        self.assertNotIn("482913", str(asked))

    def test_a_wrong_password_is_reported(self):
        for login in ("/form", "/bare", "/inside", "/locked", "/moved"):
            with self.subTest(login), self.assertRaises(server.Failure) as caught:
                self.sign_in(login, "wrong")
            self.assertEqual(str(caught.exception), "site_login")

    def test_nothing_else_is_sent_and_the_address_has_no_password(self):
        for login in ("/trap", "/address"):
            with self.subTest(login), self.assertRaises(server.Failure) as caught:
                self.sign_in(login)
            self.assertEqual(str(caught.exception), "site_login")
        self.assertEqual(Site.posts, [])
        self.assertFalse([path for path in Site.asked if "right" in path])


if __name__ == "__main__":
    unittest.main()
