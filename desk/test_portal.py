from time import time
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from . import errors, portal, providers
from .adapters import ProviderError, Reply
from .forms import UsdField, to_usd
from .models import Event, ModelEntry, Provider, Runtime

KEY = "sk-test-not-a-real-key-7Q2x"


class MoneyTests(SimpleTestCase):
    def test_round_trip_is_exact(self):
        for text, micro in (
            ("3", 3_000_000),
            ("0.1", 100_000),
            ("0.000001", 1),
            ("0", 0),
            ("10.50", 10_500_000),
        ):
            with self.subTest(text):
                self.assertEqual(UsdField().clean(text), micro)
                self.assertEqual(UsdField().clean(to_usd(micro)), micro)
        self.assertEqual((to_usd(None), to_usd(100_000)), ("", "0.1"))
        self.assertIsNone(UsdField(required=False).clean(""))


class PortalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = get_user_model().objects.create_user(
            "owner", password="right pass"
        )
        Runtime.objects.create()
        self.client.force_login(self.owner)
        master = Fernet.generate_key().decode()
        self.enterContext(patch("desk.vault.secret", return_value=master))

    def confirm(self, age=0):
        session = self.client.session
        session["confirmed_at"] = time() - age
        session.save()

    def provider(self, **options):
        options = {"kind": "anthropic", "key": KEY} | options
        return providers.create(self.owner, options.pop("name", "Main"), **options)

    def post(self, view, /, *args, **data):
        return self.client.post(reverse(view, args=args), data, follow=True)

    def test_pages_need_login_and_a_recent_password(self):
        row = self.provider()
        providers.set_enabled(row.pk, self.owner, True)
        entry = providers.save_model(row.pk, self.owner, "m1", enabled=True)
        urls = [
            reverse("provider-new"),
            reverse("provider", args=[row.pk]),
            reverse("provider-model", args=[entry.pk]),
            reverse("routes"),
        ]
        for url in [reverse("portal"), reverse("portal-confirm"), *urls]:
            self.assertIn("/login/", Client().get(url).headers["Location"])
        self.assertEqual(self.client.get(reverse("portal")).status_code, 200)
        for url in urls:
            with self.subTest(url):
                self.assertIn("/admin/confirm/", self.client.get(url)["Location"])
                self.assertIn("/admin/confirm/", self.client.post(url)["Location"])
        self.confirm()
        for url in urls:
            with self.subTest(url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response["Cache-Control"])
        self.confirm(age=portal.OPEN_FOR + 5)
        self.assertEqual(self.client.get(urls[1]).status_code, 302)
        self.assertEqual(
            self.client.post(urls[1], {"action": "disable"})["Location"], urls[1]
        )
        self.confirm(age=portal.SUBMIT_FOR + 5)
        self.client.post(urls[1], {"action": "remove-key"})
        row.refresh_from_db()
        self.assertTrue(row.sealed_key)

    def test_confirmation_checks_the_password_and_limits_attempts(self):
        target = reverse("provider-new")
        url = reverse("portal-confirm") + f"?next={target}"
        response = self.client.post(url, {"password": "right pass"})
        self.assertRedirects(response, target)
        self.client.session.flush()
        self.client.force_login(self.owner)
        for _ in range(portal.MAX_FAILURES):
            response = self.client.post(url, {"password": "wrong"})
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("confirmed_at", self.client.session)
        response = self.client.post(url, {"password": "right pass"})
        self.assertContains(response, "محاولات كثيرة")
        self.assertNotIn("confirmed_at", self.client.session)

    def test_confirmation_never_redirects_outside_the_portal(self):
        for target in (
            "https://evil.example.com",
            "//evil.example.com",
            "/admin/\\evil",
            "/logout/",
            "",
        ):
            with self.subTest(target):
                response = self.client.post(
                    reverse("portal-confirm") + f"?next={target}",
                    {"password": "right pass"},
                )
                self.assertTrue(response["Location"].startswith("/admin/"))

    def test_posts_need_a_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        response = client.post(reverse("portal-confirm"), {"password": "right pass"})
        self.assertEqual(response.status_code, 403)

    def test_add_provider_model_test_and_enable(self):
        self.confirm()
        url = reverse("provider-new") + "?kind=openai_compatible"
        data = {
            "name": "Service",
            "base_url": "https://api.example.com/v1",
            "key": KEY,
            "monthly_limit": "12.5",
        }
        response = self.client.post(url, data, follow=True)
        row = Provider.objects.get()
        self.assertEqual((row.monthly_limit, row.enabled), (12_500_000, False))
        self.assertFalse(row.share_notes)
        self.assertNotContains(response, KEY)
        self.assertContains(response, "7Q2x")
        self.post("provider", row.pk, action="model", identifier="vendor/model-1")
        entry = ModelEntry.objects.get()
        with patch(
            "desk.adapters.OpenAICompatibleAdapter.generate",
            return_value=Reply("", "m"),
        ):
            response = self.post("provider-model", entry.pk, action="test")
        self.assertContains(response, "نجح الاتصال")
        response = self.post(
            "provider-model",
            entry.pk,
            action="save",
            label="سريع",
            input_price="0.1",
            output_price="0.50",
            max_output="2048",
            enabled="on",
        )
        self.assertContains(response, "$0.1<")
        entry.refresh_from_db()
        self.assertEqual((entry.input_price, entry.output_price), (100_000, 500_000))
        self.assertTrue(entry.enabled)
        self.post("provider", row.pk, action="enable")
        row.refresh_from_db()
        self.assertTrue(row.enabled)
        self.post("provider", row.pk, action="disable")
        row.refresh_from_db()
        self.assertFalse(row.enabled)

    def test_invalid_form_never_returns_the_key(self):
        self.confirm()
        for kind in ("anthropic", "openai_compatible"):
            response = self.client.post(
                reverse("provider-new") + f"?kind={kind}",
                {
                    "name": "",
                    "key": KEY,
                    "monthly_limit": "-1",
                    "base_url": "http://x.co",
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, KEY)
        self.assertFalse(Provider.objects.exists())

    def test_service_errors_are_shown_and_nothing_is_saved(self):
        self.provider()
        self.confirm()
        url = reverse("provider-new")
        data = {"name": "Main", "monthly_limit": "10", "key": KEY}
        response = self.client.post(url + "?kind=anthropic", data)
        self.assertContains(response, "الاسم مستخدم")
        data |= {"name": "New", "base_url": "http://api.example.com"}
        response = self.client.post(url + "?kind=openai_compatible", data)
        self.assertContains(response, "HTTPS")
        with patch("desk.vault.secret", side_effect=FileNotFoundError):
            data = {"name": "Two", "monthly_limit": "10", "key": KEY}
            response = self.client.post(url + "?kind=anthropic", data)
        self.assertContains(response, "provider_key")
        self.assertEqual(Provider.objects.count(), 1)

    def test_changing_the_address_requires_the_key_again(self):
        row = self.provider(kind="openai_compatible", base_url="https://a.example.com")
        providers.set_enabled(row.pk, self.owner, True)
        self.confirm()
        data = {"action": "settings", "name": "Main", "monthly_limit": "10"}
        response = self.post(
            "provider", row.pk, base_url="https://b.example.com", **data
        )
        self.assertContains(response, "حُذف مفتاحه")
        row.refresh_from_db()
        self.assertEqual((row.sealed_key, row.enabled), ("", False))

    def test_model_list_and_provider_errors(self):
        row = self.provider()
        providers.save_model(row.pk, self.owner, "known")
        self.confirm()
        target = "desk.adapters.AnthropicAdapter.list_models"
        with patch(target, return_value=["known", "new-1", "bad name"]):
            response = self.post("provider", row.pk, action="fetch")
        self.assertContains(response, '<option value="new-1">')
        self.assertNotContains(response, '<option value="known">')
        self.assertNotContains(response, "bad name")
        with patch(target, side_effect=ProviderError("auth")):
            response = self.post("provider", row.pk, action="fetch")
        self.assertContains(response, errors.ERRORS["auth"])
        response = self.post("provider", row.pk, action="model", identifier="known")
        self.assertContains(response, "مضاف بالفعل")

    def test_every_adapter_error_has_a_message(self):
        for code in (
            "auth quota rate_limited timeout unavailable "
            "invalid_request refused incomplete "
            "bridge not_installed tool_use busy spend_cap unpriced vault "
            "run_cap bad_plan blocked too_long lost deadline stale off internal"
        ).split():
            self.assertIn(code, errors.ERRORS)

    def test_names_are_escaped_and_unknown_actions_rejected(self):
        row = self.provider(name="<script>x</script>")
        self.confirm()
        for url in (reverse("portal"), reverse("provider", args=[row.pk])):
            self.assertNotContains(self.client.get(url), "<script>x")
        events = Event.objects.count()
        response = self.client.post(reverse("provider", args=[row.pk]), {"action": "x"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Event.objects.count(), events)

    @override_settings(ENVIRONMENT="production")
    def test_production_shows_why_a_local_provider_is_blocked(self):
        row = self.provider(
            kind="openai_compatible", base_url="http://localhost:11434", key=""
        )
        self.confirm()
        response = self.client.get(reverse("provider", args=[row.pk]))
        self.assertContains(response, "العناوين المحلية متاحة في التطوير فقط")
        self.assertNotContains(response, 'value="enable"')
        response = self.post("provider", row.pk, action="enable")
        row.refresh_from_db()
        self.assertFalse(row.enabled)

    def test_owner_chooses_a_model_for_each_use(self):
        self.confirm()
        page = self.client.get(reverse("portal"))
        self.assertContains(page, "لم تختر موديلًا بعد")
        self.assertRedirects(self.client.get(reverse("routes")), reverse("portal"))
        first = self.provider()
        providers.set_enabled(first.pk, self.owner, True)
        one, two = (
            providers.save_model(first.pk, self.owner, name, enabled=True)
            for name in ("m1", "m2")
        )
        off = providers.save_model(first.pk, self.owner, "m3")
        self.assertNotContains(self.client.get(reverse("routes")), "m3")
        self.post("routes", chat=one.pk, chat_fallback=two.pk, draft=two.pk)
        chosen = providers.routes()
        self.assertEqual((chosen["chat"].primary, chosen["chat"].fallback), (one, two))
        self.assertEqual(
            (chosen["draft"].primary, chosen["draft"].fallback), (two, None)
        )
        changes = Event.objects.filter(kind="route_changed")
        self.assertEqual(changes.count(), 2)
        self.post("routes", chat=two.pk, draft=two.pk)
        self.assertEqual(changes.count(), 3)  # Only the changed use is logged.
        # An error in one use must not save the other.
        page = self.post("routes", chat=one.pk, draft=two.pk, draft_fallback=two.pk)
        self.assertContains(page, "بديلًا مختلفًا")
        self.assertEqual(providers.routes()["chat"].primary, two)
        self.post("routes", chat=off.pk, draft=two.pk)
        self.assertEqual(providers.routes()["chat"].primary, two)
        providers.set_enabled(first.pk, self.owner, False)
        self.assertContains(self.client.get(reverse("portal")), "الموديل معطّل")

    def test_subscription_needs_no_key_or_price(self):
        self.confirm()
        self.assertContains(self.client.get(reverse("provider-new")), "claude_cli")
        url = reverse("provider-new") + "?kind=claude_cli"
        page = self.client.get(url)
        for name in ("key", "base_url", "monthly_limit"):
            self.assertNotContains(page, f'name="{name}"')
        self.client.post(url, {"name": "Mine"})
        row = Provider.objects.get()
        entry = providers.save_model(row.pk, self.owner, "opus")
        page = self.client.get(reverse("provider", args=[row.pk]))
        self.assertContains(page, "تطوير فقط")
        self.assertNotContains(page, 'value="remove-key"')
        page = self.client.get(reverse("provider-model", args=[entry.pk]))
        self.assertNotContains(page, "input_price")
        self.post("provider-model", entry.pk, action="save", enabled="on")
        self.post("provider", row.pk, action="enable")
        self.assertEqual(providers.usable_models(), [entry])
        with patch("desk.portal.gateway.check_connection", return_value="auth"):
            page = self.post("provider-model", entry.pk, action="test")
        self.assertContains(page, errors.SUBSCRIPTION_AUTH)
        with override_settings(ENVIRONMENT="production"):
            self.assertNotContains(
                self.client.get(reverse("provider-new")), "claude_cli"
            )
            self.assertNotContains(self.client.get(url), 'name="name"')
            self.assertFalse(providers.usable_models())
