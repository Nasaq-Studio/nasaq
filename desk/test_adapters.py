import json
import socket
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from . import gateway, providers
from .adapters import (
    AnthropicAdapter,
    OpenAICompatibleAdapter,
    ProviderError,
    Reply,
    Request,
)
from .errors import Conflict
from .models import Call, Provider

KEY = "sk-test-not-a-real-key-7Q2x"
ASK = Request("Be brief.", [{"role": "user", "content": "سؤال"}], "m1", 300, 2)


@contextmanager
def server(status=200, body=None, headers=(), behave=None):
    """A real local HTTP server that records requests and gives one answer."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(size)) if size else None
            seen.append((self.path, dict(self.headers.items()), data))
            if behave:
                return behave(self)
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", seen
    finally:
        httpd.shutdown()
        httpd.server_close()


def drop(handler):
    handler.connection.shutdown(socket.SHUT_RDWR)


def hang(handler):
    time.sleep(1.5)


def drip(handler):
    handler.send_response(200)
    handler.send_header("Content-Length", "1000")
    handler.end_headers()
    try:
        for _ in range(30):
            handler.wfile.write(b" ")
            time.sleep(0.1)
    except OSError:
        pass


def closed_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}"


class Shared:
    """The same contract for every adapter."""

    def fails(self, code, *, lost=False, request=ASK, **options):
        with (
            server(**options) as (url, seen),
            self.assertRaises(ProviderError) as caught,
        ):
            self.adapter(url).generate(request)
        error = caught.exception
        self.assertEqual((error.code, error.lost), (code, lost))
        self.assertEqual(len(seen), 1, "Requests are never retried")
        self.assertNotIn(KEY, repr(error) + str(error))
        return error

    def test_status_codes(self):
        for status, code in (
            (400, "invalid_request"),
            (401, "auth"),
            (402, "quota"),
            (403, "auth"),
            (404, "invalid_request"),
            (408, "timeout"),
            (429, "rate_limited"),
            (500, "unavailable"),
            (504, "timeout"),
            (529, "unavailable"),
        ):
            with self.subTest(status):
                body = {"error": {"type": "x", "message": f"echo {KEY}"}}
                lost = status == 504  # The work may still have been billed.
                self.fails(code, status=status, body=body, lost=lost)

    def test_redirect_is_not_followed(self):
        with server(body=self.answer()) as (target, reached):
            error = self.fails(
                "invalid_request",
                status=307,
                body={},
                headers=[("Location", target + "/steal")],
            )
        self.assertFalse(reached)
        self.assertIsNone(error.__cause__)

    def test_lost_and_unsent_requests_are_told_apart(self):
        short = Request(ASK.system, ASK.messages, "m1", 300, 0.5)
        self.fails("timeout", lost=True, request=short, behave=hang)
        self.fails("unavailable", lost=True, behave=drop)
        with self.assertRaises(ProviderError) as caught:
            self.adapter(closed_port()).generate(ASK)
        self.assertEqual(
            (caught.exception.code, caught.exception.lost), ("unavailable", False)
        )

    def test_environment_cannot_redirect_the_key(self):
        proxy = closed_port()
        env = {"HTTP_PROXY": proxy, "http_proxy": proxy, "ALL_PROXY": proxy}
        env["ANTHROPIC_BASE_URL"] = proxy
        with patch.dict("os.environ", env), server(body=self.answer()) as (url, _):
            self.assertEqual(self.adapter(url).generate(ASK).text, "تمام")


class AnthropicAdapterTests(Shared, SimpleTestCase):
    def adapter(self, url):
        return AnthropicAdapter(KEY, url)

    def answer(self, stop="end_turn", text="تمام", **extra):
        return {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "m1-served",
            "content": [
                {"type": "thinking", "thinking": "", "signature": "s"},
                {"type": "text", "text": text},
            ],
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 10,
                "cache_read_input_tokens": 5,
                "output_tokens": 7,
            },
        } | extra

    def test_request_and_reply(self):
        with server(body=self.answer(), headers=[("request-id", "req_1")]) as (
            url,
            seen,
        ):
            reply = self.adapter(url).generate(ASK)
        self.assertEqual(
            (reply.text, reply.model, reply.input_tokens, reply.output_tokens),
            ("تمام", "m1-served", 15, 7),
        )
        self.assertEqual(reply.request_id, "req_1")
        path, headers, body = seen[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(
            body,
            {
                "model": "m1",
                "max_tokens": 300,
                "system": "Be brief.",
                "messages": ASK.messages,
            },
        )

    def test_only_complete_answers_are_accepted(self):
        for stop, code in (
            ("refusal", "refused"),
            ("max_tokens", "incomplete"),
            ("pause_turn", "incomplete"),
            ("something_new", "incomplete"),
        ):
            with self.subTest(stop):
                error = self.fails(code, body=self.answer(stop))
                self.assertEqual(error.reply.output_tokens, 7)
        self.fails("incomplete", body=self.answer(text="  "))

    def test_model_list(self):
        rows = [
            {
                "id": name,
                "type": "model",
                "display_name": name,
                "created_at": "2026-01-01T00:00:00Z",
            }
            for name in ("b", "a")
        ]
        body = {"data": rows, "has_more": False, "first_id": "b", "last_id": "a"}
        with server(body=body) as (url, seen):
            self.assertEqual(self.adapter(url).list_models(), ["a", "b"])
        self.assertTrue(seen[0][0].startswith("/v1/models"))


class OpenAICompatibleAdapterTests(Shared, SimpleTestCase):
    def adapter(self, url):
        return OpenAICompatibleAdapter(KEY, url)

    def answer(self, finish="stop", content="تمام", **message):
        return {
            "model": "m1-served",
            "choices": [
                {
                    "finish_reason": finish,
                    "message": {"role": "assistant", "content": content} | message,
                }
            ],
            "usage": {"prompt_tokens": 15, "completion_tokens": 7},
        }

    def test_request_and_reply(self):
        with server(body=self.answer(), headers=[("x-request-id", "r1")]) as (
            url,
            seen,
        ):
            reply = self.adapter(url + "/v1").generate(ASK)
        self.assertEqual(
            (reply.text, reply.model, reply.input_tokens, reply.output_tokens),
            ("تمام", "m1-served", 15, 7),
        )
        self.assertEqual(reply.request_id, "r1")
        path, headers, body = seen[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(
            body["messages"],
            [{"role": "system", "content": "Be brief."}, *ASK.messages],
        )
        self.assertEqual(body["max_tokens"], 300)
        self.assertNotIn("temperature", body)

    def test_openai_uses_its_current_limit_name(self):
        adapter = OpenAICompatibleAdapter(KEY, "https://api.openai.com/v1")
        with patch.object(adapter, "_call", return_value=(self.answer(), "")) as call:
            adapter.generate(ASK)
        payload = call.call_args.args[3]
        self.assertEqual(payload["max_completion_tokens"], 300)
        self.assertNotIn("max_tokens", payload)

    def test_keyless_server_gets_no_authorization(self):
        with server(body=self.answer()) as (url, seen):
            OpenAICompatibleAdapter("", url).generate(ASK)
        self.assertNotIn("Authorization", seen[0][1])

    def test_only_complete_answers_are_accepted(self):
        for body, code in (
            (self.answer("length"), "incomplete"),
            (self.answer("tool_calls", None), "incomplete"),
            (self.answer("content_filter"), "refused"),
            (self.answer(content=None, refusal="No"), "refused"),
            (self.answer(content="<think>open"), "incomplete"),
        ):
            with self.subTest(body):
                self.assertEqual(self.fails(code, body=body).reply.output_tokens, 7)
        with server(body=self.answer(content="<think>x</think> تمام")) as (url, _):
            self.assertEqual(self.adapter(url).generate(ASK).text, "تمام")

    def test_malformed_answers(self):
        for body in (b"<html>", [], {}, {"choices": []}, {"choices": [None]}):
            with self.subTest(body):
                self.fails("incomplete", lost=True, body=body)
        self.fails("incomplete", lost=True, body=b" " * 2_100_000)

    def test_missing_usage_is_unknown_not_zero(self):
        body = self.answer() | {"usage": None}
        with server(body=body) as (url, _):
            reply = self.adapter(url).generate(ASK)
        self.assertEqual((reply.input_tokens, reply.output_tokens), (None, None))

    def test_quota_is_not_a_rate_limit(self):
        body = {"error": {"code": "insufficient_quota"}}
        self.fails("quota", status=429, body=body)

    def test_slow_reply_meets_the_total_deadline(self):
        request = Request(ASK.system, ASK.messages, "m1", 300, 0.5)
        started = time.monotonic()
        self.fails("timeout", lost=True, request=request, behave=drip)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_chunked_reply(self):
        payload = json.dumps(self.answer()).encode()

        def chunked(handler):
            handler.protocol_version = "HTTP/1.1"
            handler.send_response(200)
            handler.send_header("Transfer-Encoding", "chunked")
            handler.send_header("Connection", "close")
            handler.end_headers()
            for start in range(0, len(payload), 20):
                part = payload[start : start + 20]
                handler.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            handler.wfile.write(b"0\r\n\r\n")
            handler.close_connection = True

        with server(behave=chunked) as (url, _):
            self.assertEqual(self.adapter(url).generate(ASK).text, "تمام")

    def test_public_name_with_a_private_address_receives_nothing(self):
        for address in ("127.0.0.1", "10.0.0.8", "169.254.169.254", "::1"):
            sock = Mock()
            sock.getpeername.return_value = (address, 443)
            with (
                self.subTest(address),
                patch(
                    "urllib3.connection.HTTPSConnection._new_conn", return_value=sock
                ),
                self.assertRaises(ProviderError) as caught,
            ):
                self.adapter("https://public.example.com/v1").generate(ASK)
            self.assertEqual(caught.exception.code, "unavailable")
            self.assertFalse(caught.exception.lost)
            sock.close.assert_called_once()
            sock.sendall.assert_not_called()

    def test_model_list(self):
        with server(body={"data": [{"id": "b"}, {"id": "a"}]}) as (url, seen):
            self.assertEqual(self.adapter(url).list_models(), ["a", "b"])
        self.assertEqual(seen[0][0], "/models")
        with server(body={"models": []}) as (url, _), self.assertRaises(ProviderError):
            self.adapter(url).list_models()


class ConnectionCheckTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        master = Fernet.generate_key().decode()
        self.enterContext(patch("desk.vault.secret", return_value=master))

    def entry(self, url, key=KEY):
        provider = providers.create(
            self.owner, "Test", "openai_compatible", base_url=url, key=key
        )
        return providers.save_model(provider.pk, self.owner, "m1")

    def answer(self, finish="stop"):
        return {"choices": [{"finish_reason": finish, "message": {"content": "OK"}}]}

    def saved(self):
        provider = Provider.objects.get()
        return provider.test_ok, provider.test_error, provider.tested_at is not None

    def test_result_is_saved(self):
        with server(body=self.answer()) as (url, seen):
            self.assertEqual(gateway.check_connection(self.entry(url)), "")
        self.assertEqual(seen[0][1]["Authorization"], f"Bearer {KEY}")
        self.assertEqual(self.saved(), (True, "", True))

    def test_cut_off_answer_still_proves_the_connection(self):
        with server(body=self.answer("length")) as (url, _):
            self.assertEqual(gateway.check_connection(self.entry(url)), "")

    def test_failure_is_saved_as_a_code(self):
        with server(status=401, body={"error": KEY}) as (url, _):
            self.assertEqual(gateway.check_connection(self.entry(url)), "auth")
        self.assertEqual(self.saved(), (False, "auth", True))

    def test_result_for_a_replaced_key_is_discarded(self):
        with server(body=self.answer()) as (url, _):
            entry = self.entry(url)

            def replace(*args):
                providers.set_key(entry.provider_id, self.owner, KEY + "new")
                return Reply("OK", "m1", 1, 1)

            with patch.object(OpenAICompatibleAdapter, "generate", side_effect=replace):
                gateway.check_connection(entry)
        self.assertEqual(self.saved(), (None, "", False))

    def test_blocked_providers_are_never_called(self):
        with server(body=self.answer()) as (url, seen):
            entry = self.entry(url)
            with override_settings(ENVIRONMENT="production"):
                with self.assertRaises(Conflict):
                    gateway.check_connection(entry)
            self.assertFalse(seen)
        keyless = providers.create(self.owner, "Empty", "anthropic")
        with self.assertRaises(Conflict):
            gateway.check_connection(
                providers.save_model(keyless.pk, self.owner, "claude-opus-5-6")
            )


class SubscriptionTests(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create_user("owner")
        self.row = providers.create(owner, "Plan", "claude_cli")
        self.model = providers.save_model(
            self.row.pk, owner, "opus", input_price=1, output_price=1
        )
        self.enterContext(patch("desk.gateway.secret", return_value="bridge-token"))
        self.enterContext(patch.dict("desk.gateway._slots", clear=True))

    def ask(self, *messages, **answer):
        """Send messages through a real local server that plays the bridge."""
        with server(**answer) as (url, seen), override_settings(BRIDGE_URL=url):
            try:
                return gateway.generate(self.model, "chat", "Rules", list(messages))
            finally:
                self.seen = seen

    def test_request_and_usage(self):
        body = {"text": " رد ", "model": "m", "input_tokens": 9, "output_tokens": 3}
        reply = self.ask(
            {"role": "user", "content": "أول"},
            {"role": "assistant", "content": "تمام"},
            {"role": "user", "content": "سؤال"},
            body=body,
        )
        self.assertEqual((reply.text, reply.output_tokens), ("رد", 3))
        path, headers, sent = self.seen[0]
        self.assertEqual(path, "/generate")
        self.assertEqual(headers["Authorization"], "Bearer bridge-token")
        self.assertEqual((sent["kind"], sent["model"]), ("claude_cli", "opus"))
        self.assertEqual(sent["system"], "Rules")
        self.assertIn("User: أول\nAssistant: تمام", sent["prompt"])
        self.assertTrue(sent["prompt"].endswith("\nسؤال"))
        call = Call.objects.get()
        self.assertEqual((call.billing, call.cost), ("subscription", None))

    def test_errors_from_the_bridge(self):
        ask = {"role": "user", "content": "سؤال"}
        for answer, code in (
            ({"body": {"error": "tool_use"}}, "tool_use"),
            ({"body": {"error": "auth"}}, "auth"),
            ({"body": {"error": "<secret>"}}, "incomplete"),
            ({"body": {"text": None}}, "incomplete"),
            ({"body": {"error": "denied"}, "status": 401}, "bridge"),
        ):
            with (
                self.subTest(code, answer=answer),
                self.assertRaises(ProviderError) as caught,
            ):
                self.ask(ask, **answer)
            self.assertEqual(caught.exception.code, code)

    def test_a_stopped_or_unset_bridge_has_its_own_code(self):
        for url in ("http://127.0.0.1:9", ""):
            with self.subTest(url), override_settings(BRIDGE_URL=url):
                self.assertEqual(gateway.check_connection(self.model), "bridge")

    @override_settings(ENVIRONMENT="production", BRIDGE_URL="http://127.0.0.1:9")
    def test_production_never_reaches_the_bridge(self):
        with self.assertRaises(Conflict):
            gateway.adapter_for(self.row)
