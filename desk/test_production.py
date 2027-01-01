"""The settings of a server, and the pages a visitor sees when something fails."""

import json
import os
import subprocess
import sys

from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase

from .test_signin import sign_in

ASK = """
import json, django
django.setup()
from django.conf import settings
from django.test import Client
def ask(**extra):
    page = Client().get("/login/", **extra)
    return [page.status_code, page.wsgi_request.is_secure(),
            page.headers.get("Strict-Transport-Security", "")]
print(json.dumps({
    "mine": ask(headers={"Host": "nasaq.example", "X-Forwarded-Proto": "https"}),
    "plain": ask(headers={"Host": "nasaq.example"}),
    "other": ask(headers={"Host": "other.example"})[0],
    "secure": settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE,
    "bridge": settings.BRIDGE_URL + settings.BROWSER_URL,
}))
"""


class ServerTests(SimpleTestCase):
    def ask(self, **env):
        done = subprocess.run(
            [sys.executable, "-c", ASK],
            env={**os.environ, "DJANGO_SETTINGS_MODULE": "nasaq.settings", **env},
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout.splitlines()[-1])

    def test_a_server_answers_its_own_name_with_secure_cookies(self):
        said = self.ask(
            NASAQ_ENV="production",
            NASAQ_HOST="nasaq.example",
            NASAQ_BRIDGE="http://bridge",
            NASAQ_BROWSER="http://browser",
        )
        self.assertEqual(said["mine"][:2], [200, True])
        self.assertIn("max-age=31536000", said["mine"][2])
        self.assertEqual(said["plain"], [200, False, ""])
        self.assertEqual(said["other"], 400)
        self.assertTrue(said["secure"])
        self.assertEqual(said["bridge"], "http://browser")

    def test_development_ignores_the_public_name(self):
        said = self.ask(NASAQ_ENV="development", NASAQ_HOST="nasaq.example")
        self.assertEqual(said["mine"][0], 400)
        self.assertFalse(said["secure"])


class ErrorPageTests(TestCase):
    def test_error_pages_are_in_arabic_and_lead_back(self):
        client = Client(enforce_csrf_checks=True)
        sign_in(client, get_user_model().objects.create(username="owner"))
        missing = client.get("/nothing-here/")
        self.assertContains(missing, "مش موجودة", status_code=404)
        self.assertContains(missing, 'href="/"', status_code=404)
        refused = client.post("/work/queue/", {"goal": "x"})
        self.assertContains(refused, "مفيش حاجة اتبعتت", status_code=403)
