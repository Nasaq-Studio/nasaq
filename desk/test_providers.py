import json
import os
from importlib import import_module
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from . import providers, vault
from .models import Call, Event, ModelEntry, Provider, Purpose, Route, Runtime
from .services import Conflict

Kind = Provider.Kind
KEY = "sk-test-not-a-real-key-7Q2x"
PRODUCTION = override_settings(ENVIRONMENT="production")


class AddressTests(SimpleTestCase):
    def test_accepts_public_https_and_local_http(self):
        for url, local in (
            ("https://api.example.com/v1/", False),
            ("https://8.8.8.8/v1", False),
            ("http://localhost:11434/v1", True),
            ("http://host.docker.internal:11434", True),
            ("http://ollama:11434", True),
            ("http://192.168.1.5", True),
            ("http://[::1]:8080", True),
            ("https://[::ffff:127.0.0.1]", True),
            ("https://169.254.169.254", True),
        ):
            with self.subTest(url):
                self.assertEqual(providers.is_local(providers.clean_url(url)), local)

    def test_rejects_unsafe_addresses(self):
        for url in (
            "",
            "ftp://example.com",
            "http://api.example.com",
            "https://user:pass@example.com",
            "https://example.com?key=1",
            "https://example.com/#x",
            "https://exa mple.com",
            "https://example.com\\@localhost",
            "https://127.1",
            "https://0x7f.0x1",
            "https://2130706433",
            "https://example.com.",
            "https://example.com:99999",
            "https://[::1",
        ):
            with self.subTest(url), self.assertRaises(Conflict):
                providers.clean_url(url)


class ProviderTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        self.master = Fernet.generate_key().decode()
        self.secret = self.enterContext(
            patch("desk.vault.secret", side_effect=lambda name: self.master)
        )

    def add(self, name="Main", kind=Kind.ANTHROPIC, **options):
        return providers.create(self.owner, name, kind, **options)

    def model(self, provider, identifier="m1", **values):
        return providers.save_model(
            provider.pk, self.owner, identifier, enabled=True, **values
        )

    def test_key_is_unreadable_in_every_table(self):
        provider = self.add(key=f"  {KEY}\n")
        self.assertEqual(providers.reveal_key(provider), KEY)
        self.assertEqual(provider.key_hint, "7Q2x")
        dump = StringIO()
        call_command("dumpdata", stdout=dump)
        rows = json.loads(dump.getvalue())
        self.assertIn("desk.provider", {row["model"] for row in rows})
        self.assertNotIn(KEY, dump.getvalue())
        self.assertNotIn(KEY[:-4], dump.getvalue())
        self.assertNotIn(KEY, repr(provider) + str(vars(provider)))

    def test_wrong_or_missing_master_key_fails_without_leaking(self):
        provider = self.add(key=KEY)
        self.master = Fernet.generate_key().decode()
        with self.assertRaises(vault.VaultError) as caught:
            providers.reveal_key(provider)
        self.assertNotIn(provider.sealed_key, str(caught.exception))
        self.secret.side_effect = FileNotFoundError
        with self.assertRaises(vault.VaultError):
            providers.reveal_key(provider)
        with self.assertRaises(vault.VaultError):
            self.add("Second", key=KEY)
        self.assertFalse(Provider.objects.filter(name="Second").exists())

    def test_key_cannot_follow_a_changed_destination(self):
        provider = self.add(
            kind=Kind.OPENAI_COMPATIBLE, base_url="https://one.example.com", key=KEY
        )
        providers.set_enabled(provider.pk, self.owner, True)
        Provider.objects.filter(pk=provider.pk).update(
            base_url="https://evil.example.com"
        )
        provider.refresh_from_db()
        with self.assertRaises(vault.VaultError):
            providers.reveal_key(provider)
        provider = providers.update(
            provider.pk, self.owner, base_url="https://two.example.com"
        )
        self.assertEqual((provider.sealed_key, provider.key_hint), ("", ""))
        self.assertFalse(provider.enabled)

    def test_other_edits_keep_the_key(self):
        provider = self.add(
            kind=Kind.OPENAI_COMPATIBLE, base_url="https://one.example.com", key=KEY
        )
        provider = providers.update(
            provider.pk,
            self.owner,
            name="Renamed",
            base_url="https://one.example.com/",
            monthly_limit=0,
        )
        self.assertEqual(providers.reveal_key(provider), KEY)
        self.assertEqual((provider.name, provider.monthly_limit), ("Renamed", 0))

    def test_enabling_requires_a_key_and_removal_disables(self):
        provider = self.add()
        self.assertFalse(provider.enabled)
        with self.assertRaises(Conflict):
            providers.set_enabled(provider.pk, self.owner, True)
        providers.set_key(provider.pk, self.owner, KEY)
        self.assertTrue(providers.set_enabled(provider.pk, self.owner, True).enabled)
        provider = providers.set_key(provider.pk, self.owner, "")
        self.assertFalse(provider.enabled)
        self.assertEqual(provider.sealed_key, "")

    def test_kinds_reject_fields_that_do_not_apply(self):
        with self.assertRaises(Conflict):
            self.add(base_url="https://proxy.example.com")
        with self.assertRaises(Conflict):
            self.add(kind=Kind.CLAUDE_CLI, key=KEY)
        for key in ("short", "has space inside", "مفتاح-طويل-جدا", "x" * 513):
            with self.subTest(key), self.assertRaises(Conflict):
                self.add(key=key)
        for row in (
            {"kind": Kind.OPENAI_COMPATIBLE},
            {"kind": Kind.ANTHROPIC, "base_url": "https://x.example.com"},
            {"kind": Kind.CODEX_CLI, "sealed_key": "x"},
        ):
            with (
                self.subTest(row),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                Provider.objects.create(name="Raw", **row)
        self.add()
        with self.assertRaises(Conflict):
            self.add()

    def test_production_refuses_development_only_providers(self):
        plan = self.add("My plan", Kind.CLAUDE_CLI)
        local = self.add(
            "Ollama", Kind.OPENAI_COMPATIBLE, base_url="http://localhost:11434"
        )
        api = self.add("API", key=KEY)
        for provider in (plan, local, api):
            providers.set_enabled(provider.pk, self.owner, True)
        providers.enforce_environment()
        with PRODUCTION:
            with self.assertRaises(ImproperlyConfigured) as caught:
                providers.enforce_environment()
            self.assertIn("My plan", str(caught.exception))
            self.assertIn("Ollama", str(caught.exception))
            self.assertNotIn("API", str(caught.exception))
            for command in ("work", "bootstrap"):
                with self.subTest(command), self.assertRaises(ImproperlyConfigured):
                    call_command(command, *(["--once"] if command == "work" else []))
            for provider in (plan, local):
                providers.set_enabled(provider.pk, self.owner, False)
                with self.assertRaises(Conflict):
                    providers.set_enabled(provider.pk, self.owner, True)
            providers.enforce_environment()

    def test_models_prices_and_routes(self):
        provider = self.add(key=KEY)
        entry = self.model(provider, input_price=3_000_000, output_price=15_000_000)
        stamp = entry.priced_at
        self.assertIsNotNone(stamp)
        self.assertEqual(self.model(provider, max_output=2048).priced_at, stamp)
        self.assertEqual(ModelEntry.objects.count(), 1)
        with self.assertRaises(Conflict):
            providers.set_route(self.owner, Purpose.CHAT, entry)
        providers.set_enabled(provider.pk, self.owner, True)
        with self.assertRaises(Conflict):
            providers.set_route(self.owner, Purpose.CHAT, entry, entry)
        other = self.model(provider, "m2")
        providers.set_route(self.owner, Purpose.CHAT, entry, other)
        providers.set_route(self.owner, Purpose.CHAT, other)
        route = Route.objects.get()
        self.assertEqual((route.primary, route.fallback), (other, None))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Route.objects.update(fallback=other)

    def test_changes_are_audited_without_the_key(self):
        provider = self.add(key=KEY)
        providers.set_enabled(provider.pk, self.owner, True)
        providers.set_enabled(provider.pk, self.owner, True)
        entry = self.model(provider)
        providers.set_route(self.owner, Purpose.DRAFT, entry)
        kinds = list(Event.objects.order_by("pk").values_list("kind", flat=True))
        self.assertEqual(
            kinds, ["provider_added", "provider_on", "model_changed", "route_changed"]
        )
        self.assertFalse(Event.objects.exclude(actor=self.owner).exists())
        Runtime.objects.create()
        self.client.force_login(self.owner)
        response = self.client.get(reverse("events"))
        self.assertContains(response, "إضافة بروفايدر")
        self.assertContains(response, "<bdi>Main</bdi>", count=4)
        self.assertNotContains(response, "7Q2x")

    def test_calls_have_no_field_for_text(self):
        fields = {f.name for f in Call._meta.get_fields()}
        self.assertFalse(fields & {"prompt", "reply", "body", "messages", "text"})


class EnvironmentTests(SimpleTestCase):
    def load(self, value):
        """Evaluate the settings source with one NASAQ_ENV value."""
        module = import_module("nasaq.settings")
        env = {"TEST_DB": "1"} | ({} if value is None else {"NASAQ_ENV": value})
        with patch.dict("os.environ", env):
            if value is None:
                os.environ.pop("NASAQ_ENV", None)
            scope = {"__file__": module.__file__, "__package__": "nasaq"}
            with open(module.__file__, encoding="utf-8") as source:
                exec(compile(source.read(), module.__file__, "exec"), scope)
        return scope["ENVIRONMENT"]

    def test_missing_value_means_production(self):
        self.assertEqual(self.load(None), "production")
        self.assertEqual(self.load(""), "production")
        self.assertEqual(self.load("development"), "development")
        for typo in ("dev", "Development", "prod"):
            with self.subTest(typo), self.assertRaises(ImproperlyConfigured):
                self.load(typo)


class SchemaTests(TestCase):
    def test_no_provider_is_created_by_migrations(self):
        self.assertIn("desk_provider", connection.introspection.table_names())
        self.assertFalse(Provider.objects.exists())
