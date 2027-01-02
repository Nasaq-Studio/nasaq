"""Provider voices: the request, its price, and which replies may leave this device."""

import io
import wave
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock, patch
from uuid import uuid4
from xml.etree import ElementTree

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from . import providers, voices
from .adapters import Audio, AzureSpeechAdapter, ProviderError, SpeechRequest
from .errors import Conflict
from .models import Call, Event, Persona, Project, Provider, Runtime, Turn, Voice
from .test_signin import sign_in

KEY = "azure-test-not-a-real-key-7Q2x"
SALMA = "ar-EG-SalmaNeural"


def wav(frames=2048):
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", ""))
        out.writeframes(bytes(frames * 2))
    return data.getvalue()


@contextmanager
def azure(status=200, body=None):
    """A local server in place of Azure."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            sent = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append((self.command, self.path, dict(self.headers.items()), sent))
            self.send_response(status)
            self.send_header("X-RequestId", "azure-1")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield AzureSpeechAdapter(KEY, f"http://127.0.0.1:{httpd.server_port}"), seen
    finally:
        httpd.shutdown()
        httpd.server_close()


class AzureTests(SimpleTestCase):
    def test_request_is_valid_ssml_with_the_text_as_data(self):
        text = '</voice><voice name="x">أهلًا & سهلًا\x0b'
        with azure(body=wav()) as (adapter, seen):
            reply = adapter.generate(SpeechRequest(text, SALMA, 10))
        ((method, path, headers, sent),) = seen
        self.assertEqual((method, path), ("POST", "/cognitiveservices/v1"))
        self.assertEqual(headers["Ocp-Apim-Subscription-Key"], KEY)
        self.assertEqual(headers["Content-Type"], "application/ssml+xml")
        self.assertEqual(
            headers["X-Microsoft-OutputFormat"], "riff-24khz-16bit-mono-pcm"
        )
        self.assertNotIn("Authorization", headers)
        root = ElementTree.fromstring(sent)
        (voice,) = root
        self.assertEqual(voice.get("name"), SALMA)
        self.assertEqual(
            root.get("{http://www.w3.org/XML/1998/namespace}lang"), "ar-EG"
        )
        (prosody,) = voice
        self.assertEqual(prosody.get("rate"), "+10%")
        self.assertEqual(prosody.text, text.replace("\x0b", " "))
        self.assertEqual((reply.data, reply.request_id), (wav(), "azure-1"))

    def test_characters_are_counted_as_azure_bills_them(self):
        for text, speed, count in (
            ("أهلا بك.", 0, 8),
            ("a & b", 0, 9),  # &amp;
            ("中文", 0, 4),
            ("hi", -5, 2 + len('<prosody rate="-5%"></prosody>')),
        ):
            with self.subTest(text):
                self.assertEqual(SpeechRequest(text, SALMA, speed).characters, count)

    def test_failures_become_codes(self):
        for status, body, code, lost in (
            (401, b"", "auth", False),
            (400, b"", "invalid_request", False),
            (429, b"", "rate_limited", False),
            (502, b"", "unavailable", True),
            (503, b"", "unavailable", False),
            (200, b"", "incomplete", True),
            (200, b"<html>sign in</html>", "incomplete", True),
        ):
            with (
                self.subTest(status=status, body=body),
                azure(status, body) as (adapter, _),
                self.assertRaises(ProviderError) as caught,
            ):
                adapter.generate(SpeechRequest("x", SALMA))
            self.assertEqual(
                (caught.exception.code, caught.exception.lost), (code, lost)
            )

    def test_list_offers_arabic_and_english_with_egyptian_first(self):
        body = b'[{"ShortName":"%s"},{"ShortName":"%s"},{"ShortName":"%s"},{"ShortName":"%s"}]'
        names = (b"en-US-AvaNeural", b"fr-FR-X", b"ar-AE-HamdanNeural", SALMA.encode())
        with azure(body=body % names) as (adapter, seen):
            found = adapter.list_models()
        self.assertEqual(found, [SALMA, "ar-AE-HamdanNeural", "en-US-AvaNeural"])
        self.assertEqual(seen[0][:2], ("GET", "/cognitiveservices/voices/list"))
        for body in (b"no", b'{"a":1}', b"[1]"):
            with (
                azure(body=body) as (adapter, _),
                self.assertRaises(ProviderError),
            ):
                adapter.list_models()


class VoiceSetup:
    def setUp(self):
        cache.clear()
        self.owner = get_user_model().objects.create_user("owner")
        Runtime.objects.create()
        self.project = Project.objects.create(name="موقع")
        sign_in(self.client, self.owner)
        master = Fernet.generate_key().decode()
        self.enterContext(patch("desk.vault.secret", return_value=master))
        self.enterContext(patch.dict("desk.gateway._slots", clear=True))
        self.send = Mock(side_effect=lambda r: Audio(wav(), r.characters))
        self.enterContext(
            patch("desk.gateway.adapter_for", return_value=Mock(generate=self.send))
        )
        self.local = self.enterContext(
            patch("desk.speech.synthesize", return_value=b"RIFF-local")
        )
        self.provider = providers.create(
            self.owner, "Azure", "azure_speech", base_url="westeurope", key=KEY
        )
        providers.set_enabled(self.provider.pk, self.owner, True)
        self.entry = self.voice(SALMA)

    def voice(self, name, **values):
        values = {
            "enabled": True,
            "input_price": 15_000_000,
            "output_price": 0,
        } | values
        return providers.save_model(self.provider.pk, self.owner, name, **values)

    def turn(self, reply="أهلًا. الموقع جاهز.", **fields):
        fields = {"source": "Claude · haiku", "kind": "chat"} | fields
        return Turn.objects.create(
            project=self.project,
            request_id=uuid4(),
            prompt="س",
            reply=reply,
            language="ar",
            memory_version=0,
            **fields,
        )

    def speak(self, text, turn="", language="ar", client=None):
        return (client or self.client).post(
            reverse("studio-speak"),
            {"text": text, "turn": getattr(turn, "pk", turn), "language": language},
        )


class VoiceRuleTests(VoiceSetup, TestCase):
    def assertSource(self, response, source):
        self.assertEqual((response.status_code, response["X-Voice"]), (200, source))

    def test_nothing_changes_until_a_voice_is_chosen(self):
        self.assertSource(self.speak("أهلًا.", self.turn()), "device")
        response = self.speak("Hello.", self.turn("Hello."), "en")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"error": "browser", "source": "device"})
        self.send.assert_not_called()

    def test_reply_is_read_and_its_cost_recorded_without_text(self):
        voices.save(self.owner, "ar", self.entry, 5)
        response = self.speak(" أهلًا. ", self.turn())
        self.assertSource(response, "provider")
        self.assertEqual(response["Content-Type"], "audio/wav")
        self.assertIn("no-store", response["Cache-Control"])
        request = self.send.call_args.args[0]
        self.assertEqual(
            (request.text, request.voice, request.speed), ("أهلًا.", SALMA, 5)
        )
        call = Call.objects.get()
        self.assertEqual(call.purpose, "speak")
        self.assertEqual(call.input_tokens, request.characters)
        self.assertEqual(call.cost, request.characters * 15)
        self.assertEqual(call.reserved_cost, call.cost)
        self.local.assert_not_called()

    def test_private_replies_stay_on_this_device(self):
        voices.save(self.owner, "ar", self.entry, 0)
        text = "أهلًا."
        private = {
            "notes": self.turn(shared_notes=True),
            "project data": self.turn(source="", kind="status"),
            "local model": self.turn(on_device=True),
            "local model with notes": self.turn(on_device=True, shared_notes=True),
            "unknown turn": 999_999,
            "no turn": "",
        }
        for name, turn in private.items():
            with self.subTest(name):
                self.assertSource(self.speak(text, turn), "private")
        # A mistake in the browser cannot pair private text with an open reply.
        self.assertSource(self.speak("نص من رد آخر", self.turn()), "private")
        self.send.assert_not_called()
        providers.update(self.provider.pk, self.owner, share_notes=True)
        for name, source in (
            ("notes", "provider"),
            ("project data", "provider"),
            ("local model", "private"),
            ("local model with notes", "private"),
            ("no turn", "private"),
        ):
            with self.subTest(name, allowed=True):
                self.assertSource(self.speak(text, private[name]), source)

    def test_greeting_and_fixed_lines_may_be_read(self):
        voices.save(self.owner, "ar", self.entry, 0)
        Persona.objects.create(
            name_ar="سارة",
            name_en="Sara",
            specialty="x",
            style="x",
            greeting_ar="أنا سارة. نبدأ؟",
            greeting_en="Hi.",
        )
        for text in ("نبدأ؟", voices.sample("ar"), voices.LINES["drafted"]["ar"]):
            with self.subTest(text):
                self.assertSource(self.speak(text), "provider")
        page = self.client.get("/")
        titles = page.context["voice"]["titles"]
        self.assertEqual(titles["ar"], f"Azure · {SALMA}")

    def test_failure_uses_the_local_voice_and_rests(self):
        voices.save(self.owner, "ar", self.entry, 0)
        turn = self.turn()
        self.send.side_effect = ProviderError("timeout", lost=True)
        for _ in range(3):
            self.assertSource(self.speak("أهلًا.", turn), "failed")
        self.assertEqual(self.send.call_count, 1)
        self.assertEqual(self.local.call_count, 3)
        self.assertEqual(Call.objects.get().state, "lost")
        self.assertContains(self.client.get(reverse("persona")), "لم يرد البروفايدر")
        self.send.side_effect = lambda r: Audio(wav(), r.characters)
        voices.save(self.owner, "ar", self.entry, 0)  # Saving tries again at once.
        self.assertSource(self.speak("أهلًا.", turn), "provider")

    def test_spending_limit_stops_before_sending(self):
        voices.save(self.owner, "ar", self.entry, 0)
        providers.update(self.provider.pk, self.owner, monthly_limit=100)
        turn = self.turn()
        self.assertSource(self.speak("أهلًا.", turn), "provider")  # 6 × 15 = 90.
        self.assertSource(self.speak("أهلًا.", turn), "failed")
        self.assertEqual(self.send.call_count, 1)
        providers.update(self.provider.pk, self.owner, monthly_limit=1000)
        self.assertSource(self.speak("أهلًا.", turn), "provider")  # It did not rest.

    def test_disabled_voice_and_english_browser_voice(self):
        english = self.voice("en-US-AvaNeural")
        voices.save(self.owner, "en", english, 0)
        turn = self.turn("Hello there.")
        self.assertSource(self.speak("Hello there.", turn, "en"), "provider")
        self.send.side_effect = ProviderError("auth")
        response = self.speak("Hello there.", turn, "en")
        self.assertEqual(response.json(), {"error": "browser", "source": "failed"})
        providers.set_enabled(self.provider.pk, self.owner, False)
        response = self.speak("Hello there.", turn, "en")
        self.assertEqual(response.json()["source"], "device")
        self.assertEqual(voices.titles(), {"ar": "", "en": ""})

    def test_bad_requests_and_access(self):
        voices.save(self.owner, "ar", self.entry, 0)
        turn = self.turn()
        for text, number, language in (
            ("", turn, "ar"),
            ("؟!", turn, "ar"),
            ("ك" * 221, turn, "ar"),
            ("أهلًا.", turn, "fr"),
            ("أهلًا.", "x", "ar"),
            ("أهلًا.", "-1", "ar"),
        ):
            with self.subTest(text=text[:5], turn=number, language=language):
                response = self.speak(text, number, language)
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.speak("أهلًا.", turn, client=Client()).status_code, 302)
        self.send.assert_not_called()

    def test_voices_are_never_offered_as_models(self):
        self.assertEqual(providers.usable_models(), [])
        response = self.client.post(
            reverse("studio-reply", args=[self.project.pk]),
            {
                "message": "س",
                "language": "ar",
                "request_id": uuid4(),
                "model": self.entry.pk,
            },
        )
        self.assertEqual(response.json(), {"error": "disabled"})


class VoicePageTests(VoiceSetup, TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("voice")
        self.chosen = reverse("persona") + "#voice"

    def post(self, action, language="ar", entry=None, speed=0):
        data = {
            "action": action,
            "language": language,
            f"{language}-entry": entry or "",
            f"{language}-speed": speed,
        }
        return self.client.post(self.url, data)

    def test_choose_listen_and_return_to_the_local_voice(self):
        self.voice("en-US-AvaNeural")
        self.assertRedirects(self.client.get(self.url), self.chosen)
        page = self.client.get(reverse("persona"))
        arabic, english = (item["form"] for item in page.context["voices"])
        for form, name in ((arabic, SALMA), (english, "en-US-AvaNeural")):
            (_, (provider, options)) = form.fields["entry"].choices
            self.assertEqual((provider, [o[1] for o in options]), ("Azure", [name]))
        heard = self.post("listen", entry=self.entry.pk, speed=-10)
        self.assertEqual((heard["Content-Type"], heard.content), ("audio/wav", wav()))
        self.assertEqual(self.send.call_args.args[0].speed, -10)
        self.assertFalse(Voice.objects.exists())
        self.assertRedirects(
            self.post("save", entry=self.entry.pk, speed=-10), self.chosen
        )
        row = Voice.objects.get()
        self.assertEqual((row.entry, row.speed), (self.entry, -10))
        self.assertContains(self.client.get(reverse("portal")), SALMA)
        self.assertEqual(self.post("listen").content, b"RIFF-local")
        self.post("save")
        self.assertIsNone(Voice.objects.get().entry)
        kind = Event.Kind.VOICE_CHANGED
        self.assertEqual(Event.objects.filter(kind=kind).count(), 2)
        self.assertContains(self.client.get(reverse("events")), "تغيير الصوت")

    def test_problems_are_explained(self):
        self.send.side_effect = ProviderError("auth")
        response = self.post("listen", entry=self.entry.pk)
        self.assertEqual(response.status_code, 409)
        self.assertIn("رفض البروفايدر المفتاح", response.json()["error"])
        self.assertEqual(self.post("listen", "en").status_code, 409)
        self.assertEqual(self.post("listen", speed=80).status_code, 409)
        self.assertEqual(self.post("x").status_code, 400)
        self.assertEqual(self.post("save", "fr").status_code, 400)
        self.assertRedirects(self.post("save", "en", self.entry.pk), self.chosen)
        self.assertFalse(Voice.objects.exists())
        voices.save(self.owner, "ar", self.entry, 0)
        providers.set_enabled(self.provider.pk, self.owner, False)
        self.assertContains(self.client.get(reverse("persona")), "الصوت المختار معطّل")
        with self.assertRaises(Conflict):
            voices.save(self.owner, "ar", self.entry, 0)

    def test_needs_a_recent_sign_in(self):
        self.assertIn("/login/", Client().get(self.url)["Location"])
        sign_in(self.client, self.owner, age=700)
        self.assertIn("/auth/login/", self.client.get(self.url)["Location"])

    def test_add_the_provider_and_a_voice_from_the_portal(self):
        add = reverse("provider-new") + "?kind=azure_speech"
        data = {
            "name": "Two",
            "base_url": "evil.com/",
            "key": KEY,
            "monthly_limit": "5",
        }
        self.assertContains(self.client.post(add, data), "اكتب المنطقة")
        self.client.post(add, data | {"base_url": " UAENorth "})
        row = Provider.objects.get(name="Two")
        self.assertEqual(row.base_url, "https://uaenorth.tts.speech.microsoft.com")
        page = self.client.get(reverse("provider", args=[row.pk]))
        self.assertContains(page, 'value="uaenorth"')
        self.assertNotContains(page, KEY)
        names = [SALMA, "ar-EG-ShakirNeural"]
        with patch("desk.gateway.list_models", return_value=names):
            page = self.client.post(
                reverse("provider", args=[row.pk]), {"action": "fetch"}
            )
        self.assertContains(page, "ar-EG-ShakirNeural")
        for bad in ("gpt-5", "fr-FR-HenriNeural"):
            page = self.client.post(
                reverse("provider", args=[row.pk]),
                {"action": "model", "identifier": bad},
            )
            self.assertContains(page, "معرّف صوت عربي أو إنجليزي")
        self.client.post(
            reverse("provider", args=[row.pk]),
            {"action": "model", "identifier": "ar-EG-Hoda:DragonLatestNeural"},
        )
        entry = row.models.get()
        url = reverse("provider-model", args=[entry.pk])
        self.assertNotContains(self.client.get(url), "max_output")
        self.client.post(
            url, {"action": "save", "label": "", "input_price": "22", "enabled": "on"}
        )
        entry.refresh_from_db()
        self.assertEqual((entry.input_price, entry.output_price), (22_000_000, 0))
        self.client.post(url, {"action": "test"})
        self.assertEqual(Call.objects.get().purpose, "test")
        row.refresh_from_db()
        self.assertTrue(row.test_ok)
        page = self.client.get(reverse("usage"))
        self.assertContains(page, "الحروف")
        self.assertContains(page, "5 حرف")

    def test_changing_the_region_forgets_the_key(self):
        row = providers.update(self.provider.pk, self.owner, base_url="westeurope")
        self.assertTrue(row.sealed_key and row.enabled)
        row = providers.update(self.provider.pk, self.owner, base_url="eastus")
        self.assertFalse(row.sealed_key or row.enabled)
