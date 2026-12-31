"""Which model answers, what it is allowed to see, and what is recorded."""

import json
from importlib import import_module
from threading import Event as Signal
from threading import Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from . import gateway, inference, providers, services
from .adapters import ProviderError, Reply
from .models import Call, Event, ModelEntry, Project, Provider, Runtime, Turn

KEY = "sk-test-not-a-real-key-7Q2x"


class RoutingTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        self.client.force_login(self.owner)
        Runtime.objects.create()
        self.project = Project.objects.create(name="Personal")
        master = Fernet.generate_key().decode()
        self.enterContext(patch("desk.vault.secret", return_value=master))
        self.enterContext(patch.dict("desk.gateway._slots", clear=True))
        self.calls = []
        self.outcomes = {}
        self.enterContext(patch("desk.gateway.adapter_for", side_effect=self.adapter))
        self.cloud = self.entry("Cloud", "big")
        self.other = self.entry("Other", "backup")
        self.local = self.entry("Local", "small", base_url="http://model:8080/v1")
        self.route("chat", self.cloud)
        self.route("draft", self.cloud)

    def entry(self, name, identifier, base_url="", **options):
        kind = "openai_compatible" if base_url else "anthropic"
        provider = providers.create(
            self.owner, name, kind, base_url=base_url, key=KEY, **options
        )
        providers.set_enabled(provider.pk, self.owner, True)
        return providers.save_model(provider.pk, self.owner, identifier, enabled=True)

    def route(self, purpose, primary, fallback=None):
        providers.set_route(self.owner, purpose, primary, fallback)

    def adapter(self, provider):
        def generate(request):
            self.calls.append((provider.name, request))
            outcome = self.outcomes.get(provider.name, "Test reply")
            if isinstance(outcome, Exception):
                raise outcome
            return Reply(outcome, request.model, 1000, 200, "req-1")

        return Mock(generate=generate)

    def send(self, text, model="", key=None):
        return self.client.post(
            reverse("studio-reply", args=[self.project.pk]),
            {
                "message": text,
                "language": "en",
                "request_id": key or uuid4(),
                "model": getattr(model, "pk", model),
            },
        )

    def seen(self):
        """Everything in the last request to a provider."""
        request = self.calls[-1][1]
        return request.system + json.dumps(request.messages, ensure_ascii=False)

    def share(self, entry, allowed):
        providers.update(entry.provider_id, self.owner, share_notes=allowed)

    def test_each_use_has_its_own_model_and_replay_does_not_call_again(self):
        self.route("draft", self.other)
        self.assertEqual(self.send("Hello").json()["source"], "Cloud · big")
        key = uuid4()
        first = self.send("Draft a guide", key=key).json()
        self.assertEqual(first["source"], "Other · backup")
        self.assertEqual(self.send("Draft a guide", key=key).json(), first)
        self.assertEqual([name for name, _ in self.calls], ["Cloud", "Other"])
        self.assertEqual(self.calls[1][1].model, "backup")
        self.assertEqual(self.project.briefs.count(), 1)

    def test_a_new_choice_applies_to_the_next_message(self):
        self.send("One")
        self.route("chat", self.other)
        self.send("Two")
        self.send("Three", model=self.local)
        self.assertEqual([name for name, _ in self.calls], ["Cloud", "Other", "Local"])

    def test_studio_offers_only_usable_models_and_no_secret(self):
        providers.set_enabled(self.other.provider_id, self.owner, False)
        page = self.client.get("/")
        self.assertContains(page, "Cloud · big")
        self.assertNotContains(page, "Other · backup")
        self.assertNotContains(page, KEY)
        self.assertNotContains(page, KEY[-4:])
        for choice in (self.other.pk, "https://example.com", 999999):
            with self.subTest(choice):
                self.assertEqual(self.send("Hi", model=choice).status_code, 409)
        self.assertFalse(self.calls)

    def test_missing_or_disabled_choice_is_reported(self):
        providers.set_enabled(self.cloud.provider_id, self.owner, False)
        result = self.send("Hi")
        self.assertEqual(
            (result.status_code, result.json()), (503, {"error": "disabled"})
        )
        status = reverse("studio-status", args=[self.project.pk])
        self.assertEqual(self.client.get(status).json()["defaults"], {})
        providers.routes()["chat"].delete()
        self.assertEqual(self.send("Hi").json(), {"error": "unrouted"})
        self.assertEqual(self.send("What are you doing?").status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertFalse(self.calls)

    @override_settings(ENVIRONMENT="production")
    def test_production_never_uses_a_local_address(self):
        self.assertNotContains(self.client.get("/"), "Local · small")
        self.assertEqual(self.send("Hi", model=self.local).status_code, 409)
        self.assertFalse(self.calls)

    def test_local_answers_and_unshared_notes_never_reach_an_outside_provider(self):
        self.share(self.local, True)
        self.send("Remember PrivateNote")
        self.send("OnlyOnDevice", model=self.local)
        self.assertIn("PrivateNote", self.seen())
        self.send("CloudTopic")
        self.send("Continue", model=self.other)
        self.assertIn("CloudTopic", self.seen())
        self.assertNotIn("OnlyOnDevice", self.seen())
        self.assertNotIn("PrivateNote", self.seen())
        self.send("Back home", model=self.local)
        self.assertIn("CloudTopic", self.seen())
        self.assertIn("OnlyOnDevice", self.seen())

    def test_disabling_notes_excludes_history_that_used_notes(self):
        self.share(self.cloud, True)
        self.send("Remember PrivateNote")
        self.outcomes["Cloud"] = "ResultWithPrivateNote"
        self.assertTrue(self.send("UseNotes").json()["shared_notes"])
        self.assertIn("PrivateNote", self.seen())
        self.share(self.cloud, False)
        result = self.send("Draft the next step").json()
        self.assertFalse(result["shared_notes"])
        self.assertNotIn("PrivateNote", self.seen())
        self.assertNotIn("UseNotes", self.seen())
        self.assertFalse(self.project.briefs.get().drafts.get().evidence.exists())

    def test_workspace_commands_need_no_model(self):
        for text in ("Remember UserNote", "What are you doing?"):
            self.assertEqual(self.send(text).json()["source"], "Workspace")
        self.assertFalse(self.calls)

    def test_fallback_runs_once_and_only_for_outages(self):
        self.route("chat", self.cloud, self.other)
        for code in ("timeout", "unavailable", "rate_limited"):
            with self.subTest(code):
                self.calls.clear()
                self.outcomes["Cloud"] = ProviderError(code)
                result = self.send("Hello").json()
                self.assertTrue(result["fallback"])
                self.assertEqual(result["source"], "Other · backup")
                self.assertEqual([name for name, _ in self.calls], ["Cloud", "Other"])
        for code in ("auth", "quota", "refused", "incomplete", "invalid_request"):
            with self.subTest(code):
                self.calls.clear()
                self.outcomes["Cloud"] = ProviderError(code)
                self.assertEqual(self.send("Hello").json(), {"error": code})
                self.assertEqual(len(self.calls), 1)

    def test_fallback_sees_only_what_it_is_allowed_to(self):
        self.share(self.cloud, True)
        self.route("chat", self.cloud, self.other)
        self.send("Remember PrivateNote")
        self.outcomes["Cloud"] = ProviderError("unavailable")
        self.assertFalse(self.send("Hello").json()["shared_notes"])
        self.assertNotIn("PrivateNote", self.seen())

    def test_an_explicit_or_unusable_fallback_hides_nothing(self):
        self.route("chat", self.cloud, self.other)
        self.outcomes["Cloud"] = ProviderError("unavailable")
        self.assertEqual(
            self.send("Hi", model=self.cloud).json(), {"error": "unavailable"}
        )
        providers.set_enabled(self.other.provider_id, self.owner, False)
        self.assertEqual(self.send("Hi").json(), {"error": "unavailable"})
        self.assertEqual(len(self.calls), 2)

    def test_double_failure_preserves_workspace(self):
        self.route("draft", self.cloud, self.other)
        self.outcomes = dict.fromkeys(("Cloud", "Other"), ProviderError("timeout"))
        self.assertEqual(self.send("Draft a document").status_code, 503)
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(self.project.turns.exists())
        self.assertFalse(self.project.briefs.exists())

    def test_worker_rewrites_with_the_current_draft_model(self):
        brief_id = self.send("Draft a guide").json()["brief"]
        self.send("Remember PrivateNote")
        brief = self.project.briefs.get(pk=brief_id)
        services.review(brief.pk, brief.drafts.get().pk, "refresh", self.owner)
        self.route("draft", self.other)
        self.outcomes["Other"] = "Second draft"
        self.assertTrue(services.step())
        self.assertEqual(self.calls[-1][0], "Other")
        self.assertNotIn("PrivateNote", self.seen())
        draft = brief.drafts.first()
        self.assertEqual(draft.body, "Second draft")
        self.assertFalse(draft.evidence.exists())

    def test_usage_is_recorded_without_text(self):
        providers.save_model(
            self.cloud.provider_id,
            self.owner,
            "big",
            input_price=3_000_000,
            output_price=15_000_001,
        )
        self.send("SecretQuestion")
        call = Call.objects.get()
        self.assertEqual((call.state, call.purpose), ("done", "chat"))
        self.assertEqual((call.input_tokens, call.output_tokens), (1000, 200))
        self.assertEqual(call.cost, 6001)  # Rounded up to a whole micro-USD.
        self.assertNotIn("SecretQuestion", str(vars(call)))
        partial = Reply("half", "big", 10, 20)
        self.outcomes["Cloud"] = ProviderError("incomplete", reply=partial)
        self.send("Again")
        self.outcomes["Cloud"] = ProviderError("timeout", lost=True)
        self.send("Again")
        lost, failed = Call.objects.all()[:2]
        self.assertEqual((failed.state, failed.output_tokens), ("failed", 20))
        self.assertEqual((lost.state, lost.error, lost.cost), ("lost", "timeout", None))

    def test_local_model_handles_one_call_at_a_time(self):
        started, finish = Signal(), Signal()

        def slow(request):
            started.set()
            finish.wait(5)
            raise ProviderError("timeout")

        entry = ModelEntry.objects.select_related("provider").get(pk=self.local.pk)
        with (
            patch("desk.gateway.adapter_for", return_value=Mock(generate=slow)),
            patch("desk.gateway._record"),
        ):

            def first():
                with self.assertRaises(ProviderError):
                    gateway.generate(entry, "chat", "", [])

            thread = Thread(target=first)
            thread.start()
            self.assertTrue(started.wait(5))
            with self.assertRaisesMessage(ProviderError, "busy"):
                gateway.generate(entry, "chat", "", [])
            finish.set()
            thread.join(5)
            with self.assertRaisesMessage(ProviderError, "timeout"):
                gateway.generate(entry, "chat", "", [])

    def test_unreadable_key_is_a_safe_error(self):
        with patch("desk.gateway.adapter_for", side_effect=inference.VaultError("x")):
            self.assertEqual(self.send("Hi").json(), {"error": "vault"})


class UpgradeTests(TestCase):
    def turn(self, source, kind="chat"):
        project, _ = Project.objects.get_or_create(name="Old")
        return Turn.objects.create(
            project=project,
            request_id=uuid4(),
            prompt="q",
            reply="a",
            language="ar",
            kind=kind,
            source=source,
            memory_version=0,
        )

    def run_migration(self):
        module = import_module("desk.migrations.0009_move_fixed_models")
        module.move_fixed_models(apps, None)

    def test_old_turns_keep_their_source_and_models_arrive_disabled(self):
        turns = [
            self.turn("qwen"),
            self.turn("dl"),
            self.turn("fallback"),
            self.turn("workspace", "status"),
        ]
        self.run_migration()
        for turn in turns:
            turn.refresh_from_db()
        self.assertEqual(
            [(turn.source, turn.on_device, turn.fallback) for turn in turns],
            [
                ("Qwen · Local", True, False),
                ("DeepSeek · dl.new", False, False),
                ("Qwen · Local", True, True),
                ("", False, False),
            ],
        )
        self.assertEqual(Provider.objects.filter(enabled=False).count(), 2)
        self.assertEqual(Event.objects.filter(kind="provider_added").count(), 2)
        self.assertFalse(providers.usable_models())
        qwen = Provider.objects.get(base_url="http://brain:8080/v1")
        providers.set_enabled(qwen.pk, None, True)
        self.assertEqual(len(providers.usable_models()), 1)

    def test_fresh_installation_gets_no_provider(self):
        self.run_migration()
        self.assertFalse(Provider.objects.exists())
