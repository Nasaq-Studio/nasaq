import json
from unittest.mock import patch
from uuid import uuid4

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from . import inference
from .models import Project, Runtime


def response(text, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(
        {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    ).encode()
    return result


class RoutingTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("owner"))
        Runtime.objects.create()
        self.project = Project.objects.create(name="Personal")
        self.url = reverse("studio-reply", args=[self.project.pk])
        self.key = self.enterContext(
            patch("desk.inference.dl_key", return_value="test-only-secret")
        )
        self.post = self.enterContext(
            patch("desk.inference.requests.post", return_value=response("Test reply"))
        )

    def send(self, text, provider="dl", share=False, key=None):
        return self.client.post(
            self.url,
            {
                "message": text,
                "language": "en",
                "request_id": key or uuid4(),
                "provider": provider,
                "share_notes": int(share),
            },
        )

    def test_cloud_request_and_replay(self):
        key = uuid4()
        first = self.send("Draft a guide", key=key).json()
        self.assertEqual(first["provider"], "dl")
        self.assertEqual(self.send("Draft a guide", key=key).json(), first)
        self.assertEqual(self.project.briefs.count(), 1)
        self.post.assert_called_once()
        args, options = self.post.call_args
        self.assertEqual(args, (inference.DL_URL,))
        self.assertFalse(options["allow_redirects"])
        self.assertEqual(options["headers"]["Authorization"], "Bearer test-only-secret")
        self.assertEqual(options["json"]["model"], inference.DL_MODEL)
        self.assertNotIn("chat_template_kwargs", options["json"])
        page = self.client.get("/")
        self.assertNotContains(page, "test-only-secret")
        self.assertContains(page, "DeepSeek")

    def test_no_local_chat_or_project_notes_in_default_cloud_context(self):
        self.send("Remember PrivateNote")
        self.send("OnlyOnDevice", provider="qwen")
        self.assertEqual(
            self.post.call_args.args[0], inference.BRAIN + "/v1/chat/completions"
        )
        self.assertFalse(self.post.call_args.kwargs["headers"])
        self.assertIn("PrivateNote", str(self.post.call_args.kwargs["json"]))
        self.send("CloudTopic")
        self.send("Continue")
        messages = str(self.post.call_args.kwargs["json"]["messages"])
        self.assertIn("CloudTopic", messages)
        self.assertNotIn("OnlyOnDevice", messages)
        self.assertNotIn("PrivateNote", messages)

    def test_disabling_notes_excludes_history_that_used_notes(self):
        self.send("Remember PrivateNote")
        self.post.return_value = response("ResultWithPrivateNote")
        self.assertTrue(self.send("UseNotes", share=True).json()["shared_notes"])
        self.assertIn("PrivateNote", str(self.post.call_args.kwargs["json"]))
        self.send("Draft the next step")
        context = str(self.post.call_args.kwargs["json"])
        self.assertNotIn("PrivateNote", context)
        self.assertNotIn("UseNotes", context)
        self.assertFalse(self.project.briefs.get().drafts.get().evidence.exists())

    def test_workspace_commands_are_local(self):
        for text in ("Remember UserNote", "What are you doing?"):
            self.assertEqual(
                self.send(text, share=True).json()["provider"], "workspace"
            )
        self.post.assert_not_called()

    def test_quota_or_timeout_tries_qwen_once_without_credentials(self):
        for cause in (
            response("quota", 429),
            requests.Timeout(),
            response("unavailable", 503),
        ):
            self.post.reset_mock()
            self.post.side_effect = [cause, response("Offline result")]
            self.assertEqual(self.send("Hello").json()["provider"], "fallback")
            self.assertEqual(self.post.call_count, 2)
            self.assertNotIn("test-only-secret", str(self.post.call_args))
            self.assertEqual(
                self.post.call_args.args[0], inference.BRAIN + "/v1/chat/completions"
            )
        self.post.side_effect = None
        self.send("Cloud again")
        self.assertNotIn("Offline result", str(self.post.call_args.kwargs["json"]))

    def test_no_key_only_calls_local(self):
        self.key.return_value = ""
        self.assertNotContains(self.client.get("/"), 'value="dl"')
        self.assertEqual(self.send("Hi").json()["provider"], "fallback")
        self.post.assert_called_once()
        self.assertEqual(
            self.post.call_args.args[0], inference.BRAIN + "/v1/chat/completions"
        )

    def test_reject_arbitrary_provider_and_invalid_sharing(self):
        self.assertEqual(self.send("hello", "https://example.com").status_code, 400)
        self.assertEqual(self.send("hi", "qwen", True).status_code, 400)
        self.post.assert_not_called()

    def test_denied_cloud_request_does_not_fall_back(self):
        self.post.return_value = response("denied", 403)
        self.assertEqual(self.send("Draft a proposal").status_code, 503)
        self.post.assert_called_once()
        self.assertFalse(self.project.turns.exists())
        self.assertFalse(self.project.briefs.exists())

    def test_double_failure_preserves_workspace(self):
        self.post.side_effect = requests.Timeout()
        self.assertEqual(self.send("Draft a document").status_code, 503)
        self.assertEqual(self.post.call_count, 2)
        self.assertFalse(self.project.turns.exists())
        self.assertFalse(self.project.briefs.exists())
