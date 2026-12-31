"""The owner's agents: who may work together, and the team screens."""

from time import time
from unittest.mock import Mock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from . import providers, team
from .adapters import ProviderError, Reply
from .errors import Conflict
from .models import Agent, Call, Event, Orchestrator, Project, Provider, Runtime

LOCAL = "http://model:8080/v1"


class TeamSetup:
    def setUp(self):
        cache.clear()
        self.owner = get_user_model().objects.create_user("owner")
        Runtime.objects.create()
        self.client.force_login(self.owner)
        master = Fernet.generate_key().decode()
        self.enterContext(patch("desk.vault.secret", return_value=master))
        self.enterContext(patch.dict("desk.gateway._slots", clear=True))
        self.send = Mock(return_value=Reply("نص الرد", "m", 10, 5))
        adapter = Mock(generate=self.send)
        self.enterContext(patch("desk.gateway.adapter_for", return_value=adapter))

    def entry(self, name, *, local=False, notes=False):
        kind = "openai_compatible" if local else "anthropic"
        row = providers.create(
            self.owner,
            name,
            kind,
            base_url=LOCAL if local else "",
            key="sk-test-key-123456",
            share_notes=notes,
        )
        providers.set_enabled(row.pk, self.owner, True)
        return providers.save_model(row.pk, self.owner, "m", enabled=True)

    def agent(self, primary=None, fallback=None, enabled=False, name="Helper"):
        row = team.save_agent(
            self.owner,
            name=name,
            summary="Helps",
            instructions="RoleText",
            primary=primary,
            fallback=fallback,
        )
        return team.set_enabled(row.pk, self.owner, True) if enabled else row

    def lead(self, primary):
        return team.save_orchestrator(
            self.owner, primary=primary, max_steps=3, max_cost=500_000
        )


class TeamRuleTests(TeamSetup, TestCase):
    def test_everyone_needs_the_same_access_as_the_orchestrator(self):
        kinds = {
            "outside": {},
            "outside+notes": {"notes": True},
            "local": {"local": True},
            "local+notes": {"local": True, "notes": True},
        }
        entries = {name: self.entry(name, **options) for name, options in kinds.items()}
        allowed = {
            "outside": {"outside", "outside+notes"},
            "outside+notes": {"outside+notes"},
            "local": {"local", "local+notes"},
            "local+notes": {"local+notes"},
        }
        agents = {
            name: self.agent(entry, name=name, enabled=True)
            for name, entry in entries.items()
        }
        for leader, members in allowed.items():
            lead = self.lead(entries[leader])
            with self.subTest(leader):
                able = {n for n, a in agents.items() if not team.unavailable(a, lead)}
                self.assertEqual(able, members)

    def test_rules_follow_a_later_change_and_cover_the_fallback(self):
        outside, notes = self.entry("Outside", notes=True), self.entry("Notes")
        lead = self.lead(outside)
        row = self.agent(outside, notes, enabled=True)
        self.assertEqual(team.unavailable(row, lead), "")
        self.assertIn("ملاحظات", team.fallback_problem(row, lead))
        providers.set_enabled(outside.provider_id, self.owner, False)
        row = team.agents().get(pk=row.pk)
        self.assertIn("معطّل", team.unavailable(row, team.orchestrator()))

    def test_no_orchestrator_means_no_privacy_conflict(self):
        row = self.agent(self.entry("Any"), enabled=True)
        self.assertEqual(team.unavailable(row, team.orchestrator()), "")

    @override_settings(ENVIRONMENT="production")
    def test_local_model_is_unavailable_in_production(self):
        with override_settings(ENVIRONMENT="development"):
            row = self.agent(self.entry("Local", local=True), enabled=True)
        self.assertTrue(team.unavailable(row, team.orchestrator()))
        with self.assertRaises(Conflict):
            team.try_agent(row, "Task")
        self.assertFalse(self.send.called)


class TeamServiceTests(TeamSetup, TestCase):
    def test_first_team_is_disabled_and_has_no_model(self):
        self.assertEqual(Agent.objects.count(), 3)
        self.assertFalse(Agent.objects.exclude(enabled=False, primary=None).exists())
        lead = Orchestrator.objects.get()
        self.assertEqual((lead.max_steps, lead.max_cost), (3, 500_000))
        for row in Agent.objects.all():
            with self.assertRaises(Conflict):
                team.set_enabled(row.pk, self.owner, True)

    def test_invalid_choices_are_refused(self):
        one, two = self.entry("One"), self.entry("Two")
        off = self.entry("Off")
        providers.set_enabled(off.provider_id, self.owner, False)
        for primary, fallback in ((off, None), (one, off), (one, one), (None, one)):
            with self.subTest(primary=primary, fallback=fallback):
                with self.assertRaises(Conflict):
                    self.agent(primary, fallback)
        with self.assertRaises(Conflict):
            self.lead(off)
        row = self.agent(one, two, enabled=True)
        with self.assertRaisesMessage(Conflict, "عطّل"):
            team.save_agent(self.owner, row.pk, primary=None)
        with self.assertRaises(Conflict):
            self.agent(one)  # The name is taken.

    def test_database_refuses_an_enabled_agent_without_a_model(self):
        for changes in ({"enabled": True}, {"fallback": self.entry("One")}):
            with self.subTest(changes), self.assertRaises(IntegrityError):
                with transaction.atomic():
                    Agent.objects.update(**changes)

    def test_changes_are_logged_once(self):
        row = self.agent(self.entry("One"), enabled=True)
        team.set_enabled(row.pk, self.owner, True)
        team.set_enabled(row.pk, self.owner, False)
        kinds = Event.objects.filter(agent=row).order_by("pk")
        self.assertEqual(
            list(kinds.values_list("kind", flat=True)),
            ["agent_added", "agent_on", "agent_off"],
        )
        page = self.client.get(reverse("events"))
        self.assertContains(page, "تفعيل Agent")
        self.assertContains(page, "Helper")


class TeamPageTests(TeamSetup, TestCase):
    def confirm(self):
        session = self.client.session
        session["confirmed_at"] = time()
        session.save()

    def post(self, view, /, *args, **data):
        return self.client.post(reverse(view, args=args), data, follow=True)

    def fields(self, **changes):
        return {
            "action": "save",
            "name": "Helper",
            "summary": "Helps",
            "instructions": "RoleText",
        } | changes

    def test_pages_need_login_and_a_recent_password(self):
        row = self.agent()
        urls = [
            reverse("agent-new"),
            reverse("orchestrator"),
            reverse("agent", args=[row.pk]),
        ]
        for url in [reverse("team"), *urls]:
            self.assertIn("/login/", Client().get(url).headers["Location"])
        self.assertContains(self.client.get(reverse("team")), "الـ Orchestrator معطّل")
        for url in urls:
            for response in (self.client.get(url), self.client.post(url, {})):
                self.assertIn(reverse("portal-confirm"), response.headers["Location"])

    def test_add_try_enable_change_and_disable(self):
        self.confirm()
        entry = self.entry("Main")
        page = self.post("agent-new", **self.fields(primary=entry.pk))
        row = Agent.objects.get(name="Helper")
        self.assertContains(page, "أُضيف الـ Agent معطّلًا")
        page = self.post("agent", row.pk, action="try", task="PrivateTask")
        self.assertContains(page, "نص الرد")
        request = self.send.call_args.args[0]
        self.assertTrue(request.system.endswith("RoleText"))
        self.assertEqual(request.messages, [{"role": "user", "content": "PrivateTask"}])
        call = Call.objects.get()
        self.assertEqual((call.purpose, call.state), ("agent", "done"))
        self.post("agent", row.pk, action="enable")
        self.assertContains(self.client.get(reverse("team")), "Main · m")
        self.post(
            "agent", row.pk, **self.fields(primary=entry.pk, instructions="NewRole")
        )
        row.refresh_from_db()
        self.assertEqual((row.enabled, row.instructions), (True, "NewRole"))
        self.post("agent", row.pk, action="disable")
        row.refresh_from_db()
        self.assertFalse(row.enabled)

    def test_trial_errors_are_explained(self):
        self.confirm()
        row = self.agent(self.entry("Main"))
        self.send.side_effect = ProviderError("auth")
        page = self.post("agent", row.pk, action="try", task="Hi")
        self.assertContains(page, "رفض البروفايدر المفتاح")
        Provider.objects.update(monthly_limit=0)
        providers.save_model(
            row.primary.provider_id, self.owner, "m", input_price=1, output_price=1
        )
        page = self.post("agent", row.pk, action="try", task="Hi")
        self.assertContains(page, "حد الصرف الشهري")
        self.assertEqual(self.send.call_count, 1)

    def test_saving_keeps_a_model_that_was_disabled_later(self):
        self.confirm()
        entry = self.entry("Main")
        row = self.agent(entry, enabled=True)
        providers.set_enabled(entry.provider_id, self.owner, False)
        self.assertContains(self.client.get(reverse("team")), "غير متاح")
        page = self.post("agent", row.pk, **self.fields(primary=entry.pk, summary="S2"))
        self.assertContains(page, "حُفظ الـ Agent")
        row.refresh_from_db()
        self.assertEqual((row.primary, row.summary), (entry, "S2"))

    def test_orchestrator_settings_and_limits(self):
        self.confirm()
        entry = self.entry("Main")
        for steps, cost in (("0", "1"), ("7", "1"), ("2", "-1"), ("2", "")):
            self.post("orchestrator", primary=entry.pk, max_steps=steps, max_cost=cost)
        self.assertIsNone(team.orchestrator().primary)
        self.post("orchestrator", primary=entry.pk, max_steps="2", max_cost="0.25")
        lead = team.orchestrator()
        self.assertEqual(
            (lead.primary, lead.max_steps, lead.max_cost), (entry, 2, 250_000)
        )
        self.assertTrue(Event.objects.filter(kind="orchestrator_changed").exists())

    def test_text_is_escaped_and_unknown_actions_rejected(self):
        self.confirm()
        row = self.agent(self.entry("Main"), name="<script>x</script>")
        self.send.return_value = Reply("<script>y</script>", "m", 1, 1)
        page = self.post("agent", row.pk, action="try", task="Hi")
        self.assertNotContains(page, "<script>")
        self.assertNotContains(self.client.get(reverse("team")), "<script>")
        url = reverse("agent", args=[row.pk])
        self.assertEqual(self.client.post(url, {"action": "x"}).status_code, 400)

    def test_chat_still_uses_the_routed_model(self):
        self.lead(self.entry("Lead"))
        self.agent(self.entry("Member"), enabled=True)
        providers.set_route(self.owner, "chat", self.entry("Routed"))
        project = Project.objects.create(name="P")
        reply = self.client.post(
            reverse("studio-reply", args=[project.pk]),
            {"message": "Hello", "language": "en", "request_id": uuid4()},
        )
        self.assertEqual(reply.json()["source"], "Routed · m")
        self.assertEqual(self.send.call_count, 1)
