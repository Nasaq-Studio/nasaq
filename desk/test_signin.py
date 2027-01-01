"""Signing in through Idenplane, and the recent sign-in that settings need."""

from datetime import timedelta
from time import time
from unittest.mock import Mock, patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from idenplane.exceptions import IdenplaneError
from idenplane.integrations.django.conf import oidc_client
from idenplane.integrations.django.models import Identity, SignInSession
from idenplane.integrations.django.sessions import SESSION_KEY
from idenplane.oidc import LogoutToken, SignInError, SignInResult
from idenplane.verify import AccessTokenClaims, TokenVerificationError

from . import auth
from .models import Project, Provider, Runtime

LEEWAY = 40  # Idenplane allows 30 seconds of clock difference.


def sign_in(client, user, age=0):
    """What a finished sign-in leaves behind, `age` seconds after it."""
    client.force_login(user)
    now = int(time())
    identity, _ = Identity.objects.get_or_create(
        user=user, issuer=settings.IDENPLANE["ISSUER"], subject="owner-subject"
    )
    row = SignInSession.objects.create(
        identity=identity,
        sid=str(uuid4()),
        auth_time=now - age,
        issued_at=now - age,
        id_token="id-token",
        expires_at=timezone.now() + timedelta(hours=8),
    )
    session = client.session
    session[SESSION_KEY] = str(row.pk)
    session.save()
    return row


def person(subject="first", *roles):
    now = int(time())
    issuer = settings.IDENPLANE["ISSUER"]
    return SignInResult(
        claims={
            "iss": issuer,
            "sub": subject,
            "sid": f"sid-{subject}",
            "iat": now,
            "auth_time": now,
            "preferred_username": "owner",
        },
        roles=AccessTokenClaims({"realm_access": {"roles": list(roles)}}),
        id_token="id-token",
    )


class SignInTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        Runtime.objects.create()
        self.url = f"{settings.IDENPLANE['ISSUER']}/authorize"

    def finish(self, result, client=None, target="/projects/"):
        """Go through both views, with Idenplane's own answers replaced."""
        client = client or self.client
        fields = {"url": self.url, "state": "s1"}
        started = Mock(url=self.url, state="s1", to_dict=lambda: dict(fields))
        side = {"side_effect": result} if isinstance(result, Exception) else {}
        with (
            patch.object(oidc_client(), "begin", return_value=started) as begin,
            patch.object(oidc_client(), "complete", return_value=result, **side),
            patch("idenplane.integrations.django.views.SignInRequest"),
        ):
            first = client.get(reverse("idenplane:login"), {"next": target})
            self.assertRedirects(first, self.url, fetch_redirect_response=False)
            self.begun = begin.call_args
            return client.get(reverse("idenplane:callback"), {"state": "s1"})

    def test_signed_out_visitors_stay_on_this_site(self):
        for url in ("/", "/projects/", "/admin/", "/admin/providers/new/"):
            with self.subTest(url):
                response = self.client.get(url)
                self.assertTrue(response["Location"].startswith("/login/?next="))
        page = self.client.get("/login/?next=/projects/")
        self.assertContains(page, "/auth/login/?next=%2Fprojects%2F")
        self.assertNotContains(page, 'type="password"')
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get("/login/")["Location"], "/")

    def test_first_person_with_the_role_becomes_the_owner(self):
        response = self.finish(person("first", auth.OWNER_ROLE))
        self.assertRedirects(response, "/projects/")
        self.assertEqual(Identity.objects.get().user, self.owner)
        self.assertEqual(get_user_model().objects.count(), 1)
        other = Client()
        response = self.finish(person("second", auth.OWNER_ROLE), other)
        self.assertContains(response, "another Idenplane account", status_code=403)
        self.assertEqual(other.get("/projects/").status_code, 302)
        self.assertEqual(Identity.objects.count(), 1)

    def test_the_role_is_checked_at_every_sign_in(self):
        for roles in ((), ("nasaq",), ("Nasaq-Owner",)):
            response = self.finish(person("first", *roles))
            self.assertContains(response, "nasaq-owner role", status_code=403)
            self.assertContains(response, "/account", status_code=403)
        self.assertFalse(Identity.objects.exists())
        self.finish(person("first", auth.OWNER_ROLE))
        other = Client()
        self.assertEqual(self.finish(person("first"), other).status_code, 403)
        self.assertEqual(other.get("/projects/").status_code, 302)

    def test_disabled_owner_and_failed_sign_in_are_refused(self):
        response = self.finish(SignInError("access_denied", "no"))
        self.assertContains(response, "cancelled", status_code=403)
        self.owner.is_active = False
        self.owner.save()
        response = self.finish(person("first", auth.OWNER_ROLE))
        self.assertContains(response, "disabled", status_code=403)
        response = self.client.get(reverse("idenplane:callback"), {"state": "other"})
        self.assertContains(response, "could not be finished", status_code=400)

    def test_never_returns_to_another_site(self):
        for target in ("https://evil.example.com", "//evil.example.com", "/\\evil.com"):
            with self.subTest(target):
                response = self.finish(
                    person("first", auth.OWNER_ROLE), Client(), target
                )
                self.assertEqual(response["Location"], "/")

    def test_idenplane_out_of_reach(self):
        error = IdenplaneError("down")
        with patch.object(oidc_client(), "begin", side_effect=error):
            response = self.client.get(reverse("idenplane:login"))
        self.assertContains(response, "did not answer", status_code=503)
        sign_in(self.client, self.owner)
        self.assertEqual(self.client.get("/projects/").status_code, 200)

    def test_passwords_no_longer_work(self):
        self.owner.set_password("right pass")
        self.owner.save()
        self.assertFalse(self.client.login(username="owner", password="right pass"))
        response = self.client.post(
            "/login/", {"username": "owner", "password": "right pass"}
        )
        self.assertEqual(response.status_code, 405)

    def test_sign_out_here_and_in_idenplane(self):
        sign_in(self.client, self.owner)
        end = settings.IDENPLANE["ISSUER"] + "/logout"
        with patch.object(oidc_client(), "logout_url", return_value=end) as logout:
            response = self.client.post(reverse("idenplane:logout"))
        self.assertEqual(response["Location"], end)
        self.assertEqual(logout.call_args.args, ("http://testserver/login/",))
        self.assertEqual(self.client.get("/projects/").status_code, 302)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        self.assertEqual(strict.post(reverse("idenplane:logout")).status_code, 403)

    def test_idenplane_can_end_a_session(self):
        row = sign_in(self.client, self.owner)
        url = reverse("idenplane:backchannel_logout")
        refused = TokenVerificationError("bad")
        server = Client(enforce_csrf_checks=True)
        with patch.object(oidc_client(), "verify_logout_token", side_effect=refused):
            self.assertEqual(server.post(url, {"logout_token": "x"}).status_code, 400)
        self.assertEqual(self.client.get("/projects/").status_code, 200)
        issuer = settings.IDENPLANE["ISSUER"]
        token = LogoutToken(issuer, "owner-subject", row.sid, int(time()))
        with patch.object(oidc_client(), "verify_logout_token", return_value=token):
            self.assertEqual(server.post(url, {"logout_token": "x"}).status_code, 200)
        response = self.client.get("/projects/")
        self.assertTrue(response["Location"].startswith("/login/"))

    def test_bootstrap_creates_the_owner_once_without_a_password(self):
        self.owner.delete()
        for _ in range(2):
            call_command("bootstrap", verbosity=0)
        owner = get_user_model().objects.get()
        self.assertFalse(owner.has_usable_password())
        self.assertEqual(Runtime.objects.count(), 1)
        self.assertEqual(Project.objects.count(), 1)


class RecentSignInTests(TestCase):
    url = "/admin/providers/new/?kind=anthropic"

    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        Runtime.objects.create()

    def assertAsksAgain(self, response):
        self.assertRedirects(
            response,
            "/auth/login/?next=%2Fadmin%2Fproviders%2Fnew%2F%3Fkind%3Danthropic"
            "&max_age=600",
            fetch_redirect_response=False,
        )

    def test_opening_needs_ten_minutes_and_saving_twenty(self):
        sign_in(self.client, self.owner, age=auth.OPEN_FOR - LEEWAY)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertIn("no-store", page["Cache-Control"])
        sign_in(self.client, self.owner, age=auth.OPEN_FOR + LEEWAY)
        self.assertAsksAgain(self.client.get(self.url))
        data = {"name": "Late", "monthly_limit": "1"}
        self.client.post(self.url, data)
        self.assertTrue(Provider.objects.filter(name="Late").exists())
        sign_in(self.client, self.owner, age=auth.SUBMIT_FOR + LEEWAY)
        self.assertAsksAgain(self.client.post(self.url, data | {"name": "Later"}))
        self.assertFalse(Provider.objects.filter(name="Later").exists())
        self.assertContains(self.client.get("/admin/"), "انتهت مدة التأكيد")

    def test_a_session_without_a_sign_in_time_is_not_enough(self):
        self.client.force_login(self.owner)
        self.assertAsksAgain(self.client.get(self.url))
        row = sign_in(self.client, self.owner)
        row.auth_time = None
        row.save()
        self.assertAsksAgain(self.client.get(self.url))
