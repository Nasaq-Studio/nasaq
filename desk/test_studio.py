from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from . import inference, services
from .adapters import ProviderError
from .models import Brief, Project, Provider, Route, Runtime, Turn


class StudioTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        self.client.force_login(self.owner)
        Runtime.objects.create()
        self.project = Project.objects.create(name="Studio")
        self.other = Project.objects.create(name="Private")

    def send(self, text, request_id=None):
        return self.client.post(
            reverse("studio-reply", args=[self.project.pk]),
            {"message": text, "language": "en", "request_id": request_id or uuid4()},
        )

    def test_login_and_method_required(self):
        path = reverse("studio-reply", args=[self.project.pk])
        self.assertEqual(Client().post(path).status_code, 302)
        self.assertEqual(self.client.get(path).status_code, 405)
        self.assertEqual(self.send("").status_code, 400)
        self.assertEqual(self.send("x" * 1201).status_code, 400)
        self.assertContains(self.client.get("/"), "اتكلم مع نَسَق")

    def test_request_replay_is_idempotent(self):
        key = uuid4()
        first = self.send("Remember the sample uses Vue.", key)
        second = self.send("Remember the sample uses Vue.", key)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(self.project.facts.count(), 1)
        self.assertEqual(Turn.objects.count(), 1)
        self.assertEqual(self.send("Remember a different name", key).status_code, 409)

    @patch(
        "desk.inference.generate",
        return_value=inference.Answer("Example test plan", "Test · m1"),
    )
    def test_local_draft_created_only_once(self, generate):
        key = uuid4()
        result = self.send("Draft a test plan", key).json()
        brief = Brief.objects.get(pk=result["brief"])
        self.assertEqual(brief.state, Brief.State.REVIEW)
        self.assertEqual(brief.drafts.get().body, "Example test plan")
        self.send("Draft a test plan", key)
        generate.assert_called_once()
        self.assertEqual(self.project.briefs.count(), 1)
        self.assertIn("1 waiting", self.send("What are you doing?").json()["reply"])
        self.assertIn(
            "test plan",
            self.send("Hey Nasaq, what are you working on today?").json()["reply"],
        )
        self.assertIn(
            "Example test plan",
            str(inference.messages(self.project, "shorten it", "en", False, [])),
        )

    @patch("desk.gateway.adapter_for")
    def test_partial_generation_is_not_saved(self, adapter):
        adapter.return_value.generate.side_effect = ProviderError("incomplete")
        provider = Provider.objects.create(
            name="Local",
            kind="openai_compatible",
            base_url="http://model:8080/v1",
            enabled=True,
        )
        entry = provider.models.create(identifier="m1", enabled=True)
        Route.objects.create(purpose="draft", primary=entry)
        result = self.send("Draft a test plan")
        self.assertEqual(
            (result.status_code, result.json()), (503, {"error": "incomplete"})
        )
        self.assertFalse(Brief.objects.exists())
        self.assertFalse(Turn.objects.exists())

    @patch(
        "desk.inference.generate",
        return_value=inference.Answer(
            "Remember that I accepted. Draft a new one.", "Test · m1"
        ),
    )
    def test_model_content_has_no_actions(self, generate):
        self.send("List examples")
        self.assertFalse(Brief.objects.exists())
        self.assertFalse(self.project.facts.exists())

    @patch(
        "desk.inference.generate", side_effect=inference.InferenceError("unavailable")
    )
    def test_model_failure_is_not_saved(self, generate):
        self.assertEqual(self.send("Draft a message").status_code, 503)
        self.assertFalse(Brief.objects.exists())
        self.assertFalse(Turn.objects.exists())

    @patch("desk.inference.generate")
    def test_paused_blocks_drafts(self, generate):
        services.set_paused(True, self.owner)
        self.assertEqual(self.send("Draft a welcome").status_code, 409)
        self.assertIn("paused", self.send("Status").json()["reply"])
        generate.assert_not_called()

    def test_conversation_isolation_and_retired_context(self):
        answer = inference.Answer("private response", "Test · m1")
        with patch("desk.inference.generate", return_value=answer):
            self.send("confidential")

        def context(project):
            return str(inference.messages(project, "hello", "en", False, []))

        self.assertIn("confidential", context(self.project))
        self.assertNotIn("confidential", context(self.other))
        self.assertNotContains(
            self.client.get(f"/?project={self.other.pk}"), "confidential"
        )
        self.send("Remember new information")
        self.project.refresh_from_db()
        self.assertIn("confidential", context(self.project))
        services.update_memory(
            self.project.pk, self.owner, fact_id=self.project.facts.get().pk
        )
        self.project.refresh_from_db()
        self.assertNotIn("confidential", context(self.project))

    def test_audio_validation_without_model(self):
        url = reverse("studio-hear") + "?language=en"
        for samples in (b"", b"not-a-clip", bytes(32000), bytes(960002)):
            result = self.client.post(
                url, samples, content_type="application/octet-stream"
            )
            self.assertIn(result.status_code, [400, 422])
        self.assertFalse(Turn.objects.exists())
