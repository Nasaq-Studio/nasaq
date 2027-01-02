"""Google's voices: the request, the sound as it arrives, and the persona's choice."""

import base64
import io
import json
import wave
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import gateway, providers, voices
from .adapters import GeminiSpeechAdapter, ProviderError, SpeechRequest
from .gemini_voices import EGYPTIAN, LABELS
from .models import Call, ModelEntry, Provider, Voice
from .test_voices import VoiceSetup

KEY = "gemini-test-not-a-real-key-9Z"
MAN, WOMAN = "ar-eg-techagent-12", "ar-eg-commercial-9"


def event(kind, **values):
    return b"data: " + json.dumps({"event_type": kind} | values).encode() + b"\n\n"


def sound(data):
    delta = {"type": "audio", "data": base64.b64encode(data).decode()}
    return event("step.delta", delta=delta)


DONE = event("interaction.completed", interaction={"status": "completed"})


@contextmanager
def google(*answers):
    """A local server in place of Google. Each answer is `(status, body)`."""
    seen, left = [], list(answers)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            sent = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append((self.path, dict(self.headers.items()), sent))
            status, body = left.pop(0)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_port}"
        yield GeminiSpeechAdapter(KEY, url), seen
    finally:
        httpd.shutdown()
        httpd.server_close()


class GeminiTests(SimpleTestCase):
    def test_request_and_sound(self):
        body = b": hello\n\n" + event("step.start") + sound(b"abc") + sound(b"d") + DONE
        with google((200, body)) as (adapter, seen):
            pieces = list(adapter.stream(SpeechRequest("أهلًا", MAN, 10)))
        self.assertEqual(pieces, [b"ab", b"cd"])  # Never half a sample.
        ((path, headers, sent),) = seen
        sent = json.loads(sent)
        self.assertEqual(path, "/v1beta/interactions")
        self.assertEqual(headers["x-goog-api-key"], KEY)
        self.assertNotIn(KEY, path)
        self.assertNotIn("Authorization", headers)
        self.assertEqual(sent["model"], "gemini-3.8-flash-tts")
        self.assertIs(sent["store"], False)
        self.assertEqual(sent["generation_config"], {"speech_config": [{"voice": MAN}]})
        (text,) = sent["input"][0]["content"]
        self.assertEqual(text["text"], "أهلًا")
        self.assertIn("slightly faster", text["annotations"][0]["style"])

    def test_one_file_for_listening(self):
        with google((200, sound(b"abcd") + DONE)) as (adapter, _):
            reply = adapter.generate(SpeechRequest("x", MAN))
        with wave.open(io.BytesIO(reply.data)) as file:
            self.assertEqual((file.getframerate(), file.getnframes()), (24000, 2))

    def test_second_model_is_used_when_the_first_has_no_requests_left(self):
        with google((429, b""), (200, sound(b"ab") + DONE)) as (adapter, seen):
            self.assertEqual(list(adapter.stream(SpeechRequest("x", MAN))), [b"ab"])
        self.assertEqual(
            [json.loads(sent)["model"] for _, _, sent in seen],
            list(GeminiSpeechAdapter.MODELS),
        )

    def test_failures_become_codes(self):
        for answers, code, lost in (
            ([(429, b""), (429, b"")], "rate_limited", False),
            ([(403, b"")], "auth", False),
            ([(503, b"")], "unavailable", False),
            ([(200, b"")], "incomplete", True),
            ([(200, sound(b"ab"))], "incomplete", True),  # Cut before the end.
            ([(200, b"data: nonsense\n")], "incomplete", True),
            ([(200, event("error"))], "unavailable", True),
            ([(200, DONE)], "incomplete", True),
        ):
            with (
                self.subTest(answers=answers),
                google(*answers) as (adapter, seen),
                self.assertRaises(ProviderError) as caught,
            ):
                list(adapter.stream(SpeechRequest("x", MAN)))
            self.assertEqual(
                (caught.exception.code, caught.exception.lost), (code, lost)
            )
            self.assertEqual(len(seen), len(answers))

    def test_list(self):
        body = json.dumps({"voices": [{"id": WOMAN}, {"id": MAN}]}).encode()
        with google((200, body)) as (adapter, seen):
            self.assertEqual(adapter.list_models(), [WOMAN, MAN])
        self.assertIn("language_code=ar-EG", seen[0][0])

    def test_labels_are_distinct(self):
        names = [name for _, group in EGYPTIAN for name, _ in group]
        self.assertEqual(len(names), 92)
        self.assertEqual(len(set(names)), 92)
        self.assertEqual(len(set(LABELS.values())), 92)


class WholeReplyTests(VoiceSetup, TestCase):
    def setUp(self):
        super().setUp()
        self.gemini = providers.create(self.owner, "Gemini", "gemini_speech", key=KEY)
        providers.set_enabled(self.gemini.pk, self.owner, True)
        self.stream = Mock(side_effect=lambda request: iter([b"ab", b"cd"]))
        gateway.adapter_for.return_value.stream = self.stream
        self.url = reverse("voice")

    def pick(self, name=MAN, language="ar", action="save"):
        return self.client.post(
            self.url,
            {
                "action": action,
                "language": language,
                f"{language}-entry": f"{self.gemini.pk}:{name}",
                f"{language}-speed": 0,
            },
        )

    def whole(self, text, turn=""):
        return self.client.post(
            reverse("studio-speak"),
            {
                "text": text,
                "turn": getattr(turn, "pk", turn),
                "language": "ar",
                "whole": 1,
            },
        )

    def test_choose_in_the_persona_settings(self):
        page = self.client.get(reverse("persona"))
        self.assertContains(page, "Gemini · رجالة")
        self.assertContains(page, LABELS[WOMAN])
        self.assertRedirects(
            self.pick(), reverse("persona") + "#voice", fetch_redirect_response=False
        )
        row = Voice.objects.get()
        self.assertEqual((row.entry.identifier, row.entry.enabled), (MAN, True))
        self.assertEqual(row.entry.input_price, voices.GEMINI_PRICE)
        self.assertEqual(voices.titles()["ar"], f"Gemini · {LABELS[MAN]}")
        (arabic, _) = self.client.get(reverse("persona")).context["voices"]
        self.assertIn(
            f'<option value="{self.gemini.pk}:{MAN}" selected>',
            str(arabic["form"]["entry"]),
        )
        # The next one takes the corrected price. The same voice may read English.
        providers.save_model(
            self.gemini.pk, self.owner, MAN, input_price=0, output_price=0
        )
        self.pick(WOMAN, "en")
        entry = Voice.objects.get(language="en").entry
        self.assertEqual((entry.identifier, entry.input_price), (WOMAN, 0))

    def test_listening_changes_nothing_in_use(self):
        heard = self.pick(action="listen")
        self.assertEqual(heard["Content-Type"], "audio/wav")
        self.assertFalse(Voice.objects.exists())
        self.assertFalse(ModelEntry.objects.get(identifier=MAN).enabled)
        self.pick()  # The page still holds the value from before listening.
        self.assertEqual(Voice.objects.get().entry.identifier, MAN)

    def test_unknown_voices_are_refused(self):
        self.pick("ar-eg-nobody")
        self.pick("gpt-5")
        self.assertFalse(Voice.objects.exists())
        self.assertFalse(self.gemini.models.exists())

    def test_whole_reply_is_one_request(self):
        self.pick()
        text = "أهلًا. الموقع *جاهز*."
        response = self.whole(text, self.turn(text))
        self.assertEqual((response.status_code, response["X-Voice"]), (200, "provider"))
        self.assertEqual(b"".join(response.streaming_content), b"abcd")
        self.assertEqual(self.stream.call_args.args[0].text, "أهلًا. الموقع جاهز.")
        call = Call.objects.get()
        self.assertEqual((call.state, call.purpose), ("done", "speak"))
        self.assertEqual(call.input_tokens, len("أهلًا. الموقع جاهز."))

    def test_stopping_half_way_is_recorded_and_frees_the_place(self):
        self.pick()
        entry = Voice.objects.get().entry
        for _ in range(4):  # One more than the places.
            pieces = gateway.read_aloud(entry, "أهلًا.")
            self.assertEqual(next(pieces), b"ab")
            pieces.close()
        self.assertEqual(Call.objects.filter(state="done").count(), 4)

    def test_private_replies_stay_here(self):
        self.pick()
        turn = self.turn(shared_notes=True)
        response = self.whole("أهلًا.", turn)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"error": "phrases", "source": "private"})
        self.assertEqual(self.speak("أهلًا.", turn)["X-Voice"], "private")
        self.stream.assert_not_called()
        self.send.assert_not_called()

    def test_failure_rests_and_phrases_never_use_up_requests(self):
        self.pick()
        turn = self.turn()
        self.stream.side_effect = ProviderError("rate_limited")
        for _ in range(3):
            response = self.whole("أهلًا.", turn)
            self.assertEqual(response.json(), {"error": "phrases", "source": "failed"})
        self.assertEqual(self.stream.call_count, 1)
        cache.clear()
        self.assertEqual(self.speak("أهلًا.", turn)["X-Voice"], "failed")
        self.send.assert_not_called()

    def test_other_voices_are_asked_for_phrases(self):
        voices.save(self.owner, "ar", self.entry, 0)
        response = self.whole("أهلًا.", self.turn())
        self.assertEqual(response.json(), {"error": "phrases", "source": ""})

    def test_testing_the_key_uses_no_request(self):
        self.pick()
        entry = Voice.objects.get().entry
        gateway.adapter_for.return_value.list_models = Mock(return_value=[MAN])
        self.assertEqual(gateway.check_connection(entry), "")
        self.send.assert_not_called()
        self.stream.assert_not_called()

    def test_add_from_the_portal(self):
        add = reverse("provider-new") + "?kind=gemini_speech"
        self.assertNotContains(self.client.get(add), "base_url")
        self.client.post(add, {"name": "G2", "key": KEY, "monthly_limit": "5"})
        row = Provider.objects.get(name="G2")
        self.assertEqual((row.base_url, bool(row.sealed_key)), ("", True))
        page = self.client.get(reverse("provider", args=[row.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, KEY)
