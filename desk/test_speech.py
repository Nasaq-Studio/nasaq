import io
import wave
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from . import speech
from .models import Turn


class SpeechTests(TestCase):
    def setUp(self):
        self.url = reverse("studio-speak")
        self.owner = get_user_model().objects.create_user("owner")
        self.client.force_login(self.owner)
        self.voice = self.enterContext(patch("desk.speech._voice")).return_value

    def test_private_endpoint(self):
        self.assertEqual(
            Client().post(self.url, {"text": "مرحبا", "language": "ar"}).status_code,
            302,
        )
        self.assertEqual(self.client.get(self.url).status_code, 405)
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.owner)
        self.assertEqual(
            browser.post(self.url, {"text": "مرحبا", "language": "ar"}).status_code, 403
        )
        self.voice.synthesize_wav.assert_not_called()

    def test_bounded_plain_text(self):
        for text in ["", "؟!!!", "\x00", "ك" * (speech.MAX_PHRASE + 1)]:
            self.assertEqual(
                self.client.post(
                    self.url, {"text": text, "language": "ar"}
                ).status_code,
                400,
            )
        self.voice.synthesize_wav.assert_not_called()

    def test_audio_is_uncached_and_does_not_create_history(self):
        def render(phrase, wav):
            self.assertEqual(phrase, "أنا نسق")
            wav.setparams((1, 2, 22050, 0, "NONE", ""))
            wav.writeframes(bytes(2048))

        self.voice.synthesize_wav.side_effect = render
        result = self.client.post(self.url, {"text": "أنا **نَسَق**", "language": "ar"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result["Content-Type"], "audio/wav")
        self.assertIn("no-store", result["Cache-Control"])
        with wave.open(io.BytesIO(result.content)) as stream:
            self.assertEqual(stream.getnframes(), 1024)
        self.assertFalse(Turn.objects.exists())

    def test_unavailable_voice_is_recoverable(self):
        self.voice.synthesize_wav.side_effect = RuntimeError("private data")
        result = self.client.post(self.url, {"text": "صباح الخير", "language": "ar"})
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json(), {"error": "voice"})
        self.assertFalse(speech._lock.locked())
