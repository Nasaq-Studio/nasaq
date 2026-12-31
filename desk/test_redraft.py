from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase

from . import conversation, inference, services
from .models import Brief, Project, Runtime


class RedraftTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        Runtime.objects.create()
        self.project = Project.objects.create(name="Studio")
        self.generate = self.enterContext(
            patch("desk.inference.generate", return_value="First AI draft")
        )

    def say(self, text, **options):
        self.project.refresh_from_db()
        return conversation.reply(
            self.project, uuid4(), text, "ar", self.owner, **options
        )

    def stale_draft(self):
        self.turn = self.say("اكتب لي مسودة دليل", provider="dl")
        self.say("تذكر النظام Ubuntu")
        brief = self.turn.brief
        services.review(brief.pk, brief.drafts.first().pk, "refresh", self.owner)
        self.generate.reset_mock()
        self.generate.return_value = "Second AI draft"
        return brief

    def test_refresh_uses_local_model_and_current_notes(self):
        brief = self.stale_draft()
        self.assertTrue(services.step())
        args, options = self.generate.call_args
        self.assertEqual(args[1:4], ("اكتب لي مسودة دليل", "ar", True))
        self.assertEqual([fact.body for fact in args[4]], ["النظام Ubuntu"])
        self.assertEqual(options, {"before": self.turn.pk})
        brief.refresh_from_db()
        draft = brief.drafts.first()
        self.assertEqual(draft.body, "Second AI draft")
        self.assertEqual(draft.evidence.count(), 1)
        services.review(brief.pk, draft.pk, "accept", self.owner)

    def test_model_failure_keeps_previous_draft_and_can_be_retried(self):
        brief = self.stale_draft()
        self.generate.side_effect = inference.InferenceError("model")
        with self.assertLogs("desk.services", level="ERROR"):
            services.step()
        brief.refresh_from_db()
        self.assertEqual(brief.state, Brief.State.FAILED)
        draft = brief.drafts.get()
        self.assertFalse(services.step())
        self.generate.side_effect = None
        services.review(brief.pk, draft.pk, "refresh", self.owner)
        services.step()
        self.assertEqual(brief.drafts.first().body, "Second AI draft")

    def test_changes_during_generation_are_not_overwritten(self):
        brief = self.stale_draft()

        def learn(*args, **kwargs):
            services.update_memory(
                self.project.pk, self.owner, body="جديدة", source="اختبار"
            )
            return "Outdated"

        self.generate.side_effect = learn
        self.assertTrue(services.step())
        self.assertEqual(brief.drafts.count(), 1)

        def pause(*args, **kwargs):
            services.set_paused(True, self.owner)
            return "Paused"

        self.generate.side_effect = pause
        self.assertFalse(services.step())
        self.assertEqual(brief.drafts.count(), 1)
        services.set_paused(False, self.owner)
        self.generate.side_effect = None
        services.step()
        draft = brief.drafts.first()
        self.assertEqual(draft.body, "Second AI draft")
        self.assertEqual(draft.evidence.count(), 2)

    def test_replaced_draft_is_not_model_context(self):
        self.say("سؤال سابق")
        self.stale_draft()
        self.project.refresh_from_db()
        context = str(
            inference.messages(self.project, "x", "ar", True, [], before=self.turn.pk)
        )
        self.assertIn("سؤال سابق", context)
        self.assertNotIn("اكتب لي مسودة دليل", context)

    def test_workspace_request_still_uses_the_template(self):
        brief, _ = services.submit(
            self.project, "manual-1", Brief.Service.DOCS, "توثيق", self.owner
        )
        services.step()
        self.generate.assert_not_called()
        self.assertIn("توثيق", brief.drafts.get().body)

    def test_upgrade_does_not_revive_old_context(self):
        self.say("حديث قديم")
        Project.objects.update(memory_version=3)
        migration = import_module("desk.migrations.0005_project_context_version")
        migration.keep_retired_text_out(apps, None)
        self.project.refresh_from_db()
        self.assertEqual(self.project.context_version, 3)
        self.assertNotIn(
            "حديث قديم", str(inference.messages(self.project, "x", "ar", False, []))
        )
