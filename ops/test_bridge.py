"""Run on the host: python -m unittest discover -s ops"""

import base64
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from itertools import pairwise
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import bridge

TOKEN = "test-token-that-is-long-enough"
INIT = {
    "type": "system",
    "subtype": "init",
    "tools": [],
    "mcp_servers": [],
    "apiKeySource": "none",
    "model": "claude-x",
}


def said(text, kind="text"):
    return {"type": "assistant", "message": {"content": [{"type": kind, "text": text}]}}


def result(**values):
    base = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "stop_reason": "end_turn",
        "result": "رد",
        "usage": {"input_tokens": 2, "cache_read_input_tokens": 5, "output_tokens": 3},
    }
    return base | values


def item(kind, state="completed", **values):
    return {"type": f"item.{state}", "item": {"type": kind, **values}}


DONE = {"type": "turn.completed", "usage": {"input_tokens": 7, "output_tokens": 3}}


class Programs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def ask(self, kind, events, /, *, seconds=20, before="", after="", **changes):
        """Run a stand-in program that records its input and prints the events."""
        lines = [json.dumps(event) for event in events]
        script = self.folder / "program.py"
        script.write_text(
            "import json, os, sys, time, subprocess\n"
            "text = sys.stdin.buffer.read().decode()\n"
            f"out = open({str(self.folder / 'seen.json')!r}, 'w')\n"
            "files = [open(a, encoding='utf-8').read() for a in sys.argv"
            " if a.endswith('system.txt')]\n"
            "json.dump([text, sys.argv, dict(os.environ), os.getcwd(), files], out)\n"
            f"out.close()\n{before}\n"
            f"for line in {lines!r}: print(line, flush=True)\n{after}\n",
            encoding="utf-8",
        )
        request = {
            "kind": kind,
            "model": "m1",
            "system": "Rules قاعدة",
            "prompt": "سؤال",
            "timeout": seconds,
        }
        with patch("bridge.program", return_value=[sys.executable, str(script)]):
            return bridge.generate(request | changes)

    def seen(self):
        return json.loads((self.folder / "seen.json").read_text())

    def refuse(self, code, *args, **kwargs):
        with self.assertRaises(bridge.Failure) as caught:
            self.ask(*args, **kwargs)
        self.assertEqual(str(caught.exception), code)


class BridgeTests(Programs):
    def test_claude_answer(self):
        reply = self.ask("claude_cli", [INIT, said("", "thinking"), result()])
        expected = {"text": "رد", "model": "claude-x"}
        self.assertEqual(reply, expected | {"input_tokens": 7, "output_tokens": 3})
        text, arguments, _, folder, files = self.seen()
        self.assertEqual((text, files), ("سؤال", ["Rules قاعدة"]))
        self.assertNotIn("قاعدة", str(arguments))
        self.assertEqual(arguments[arguments.index("--tools") + 1], "")
        self.assertFalse(Path(folder).exists())

    def test_codex_answer_is_the_last_message(self):
        events = [
            item("error", message="warning"),
            item("agent_message", text="هفكر"),
            item("reasoning"),
            item("agent_message", text="رد"),
            DONE,
        ]
        reply = self.ask("codex_cli", events)
        self.assertEqual((reply["text"], reply["output_tokens"]), ("رد", 3))
        text, arguments, *_ = self.seen()
        self.assertEqual(text, "Rules قاعدة\n\nسؤال")
        self.assertNotIn("قاعدة", str(arguments))
        self.assertIn("code_mode_host", arguments)

    def test_any_tool_rejects_the_answer_and_ends_the_program(self):
        marker = self.folder / "still-running"
        late = f"time.sleep(3); open({str(marker)!r}, 'w').close()"
        for kind, events in (
            ("claude_cli", [INIT | {"tools": ["Bash"]}]),
            ("claude_cli", [INIT | {"mcp_servers": [{"name": "x"}]}]),
            ("claude_cli", [INIT, said("", "tool_use")]),
            ("claude_cli", [INIT, {"type": "user", "message": {}}]),
            ("codex_cli", [item("tool_call", "started")]),
            ("codex_cli", [item("command_execution", "started")]),
            ("codex_cli", [item("something_new")]),
        ):
            with self.subTest(events=events):
                self.refuse("tool_use", kind, events, after=late)
        time.sleep(3.5)
        self.assertFalse(marker.exists())

    def test_program_errors_become_codes(self):
        failed = {"type": "turn.failed", "error": {"message": ""}}
        for code, kind, events in (
            ("auth", "claude_cli", [INIT | {"apiKeySource": "ANTHROPIC_API_KEY"}]),
            (
                "rate_limited",
                "claude_cli",
                [INIT, result(is_error=True, api_error_status=429)],
            ),
            (
                "invalid_request",
                "claude_cli",
                [INIT, result(is_error=True, api_error_status=404)],
            ),
            (
                "auth",
                "claude_cli",
                [INIT, result(is_error=True, result="Please run /login")],
            ),
            ("refused", "claude_cli", [INIT, result(stop_reason="refusal")]),
            ("incomplete", "claude_cli", [INIT, result(stop_reason="max_tokens")]),
            ("incomplete", "claude_cli", [INIT]),
            ("incomplete", "claude_cli", [result()]),
            ("incomplete", "codex_cli", [item("agent_message", text="half")]),
            ("incomplete", "codex_cli", ["not an event"]),
            (
                "rate_limited",
                "codex_cli",
                [{"type": "error", "message": "You've hit your usage limit."}, failed],
            ),
            (
                "invalid_request",
                "codex_cli",
                [{"type": "error", "message": "The 'x' model is not supported"}],
            ),
        ):
            with self.subTest(code, events=events):
                self.refuse(code, kind, events)

    def test_a_missing_sign_in_is_reported(self):
        say = "print('Error: Not logged in. Run `codex login`', file=sys.stderr)"
        self.refuse("auth", "codex_cli", [], before=say)
        self.refuse("unavailable", "codex_cli", [])

    def test_timeout_ends_the_program_and_its_children(self):
        marker = self.folder / "child-lived"
        child = f"import time; time.sleep(4); open({str(marker)!r}, 'w').close()"
        before = f"subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
        started = time.monotonic()
        self.refuse("timeout", "claude_cli", [INIT], seconds=1.5, before=before)
        self.assertLess(time.monotonic() - started, 10)
        time.sleep(4)
        self.assertFalse(marker.exists())

    def test_api_keys_are_not_passed_on(self):
        names = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
        with patch.dict(os.environ, dict.fromkeys(names, "value")):
            self.ask("claude_cli", [INIT, result()])
        self.assertFalse(set(names) & set(self.seen()[2]))

    def test_invalid_requests_start_nothing(self):
        for changes in (
            {"kind": "bash"},
            {"model": "--dangerously-skip-permissions"},
            {"model": "a b"},
            {"model": None},
            {"prompt": " "},
            {"system": None},
            {"timeout": 9999},
            {"timeout": True},
        ):
            with self.subTest(changes):
                self.refuse("invalid_request", "claude_cli", [INIT], **changes)
        self.assertFalse((self.folder / "seen.json").exists())


PNG = b"\x89PNG\r\n\x1a\npicture"
THREAD = "01a2d09e-b39a-73c2-a5e5-96ad9877aaad"
BEGIN = {"type": "thread.started", "thread_id": THREAD}


def used(tool):
    return item("tool_call", "started", tool=tool)


class DrawingTests(Programs):
    def setUp(self):
        super().setUp()
        self.home = self.folder / "codex"
        self.made = self.home / "generated_images" / THREAD
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home)}))

    def draw(self, events, picture=PNG, **changes):
        if picture:
            self.made.mkdir(parents=True, exist_ok=True)
            (self.made / "call_1.png").write_bytes(picture)
        request = {"images": [base64.b64encode(PNG).decode()] * 2} | changes
        with patch("bridge.generate", bridge.draw):
            return self.ask("codex_cli", events, **request)

    def refuse_drawing(self, code, events, **changes):
        with self.assertRaises(bridge.Failure) as caught:
            self.draw(events, **changes)
        self.assertEqual(str(caught.exception), code)

    def test_the_picture_is_returned_and_deleted(self):
        other = self.home / "generated_images" / "other"
        other.mkdir(parents=True)
        events = [BEGIN, used("exec"), used("image_generation"), DONE]
        reply = self.draw(events)
        self.assertEqual(base64.b64decode(reply["image"]), PNG)
        self.assertEqual(reply["input_tokens"], 7)
        self.assertFalse(self.made.exists())
        self.assertTrue(other.exists())
        text, arguments, _, folder, _ = self.seen()
        self.assertIn("سؤال", text)
        self.assertNotIn("سؤال", str(arguments))
        self.assertEqual(arguments.count("--image"), 2)
        self.assertEqual(arguments[-1], "-")
        on = {b for a, b in pairwise(arguments) if a == "--enable"}
        off = {b for a, b in pairwise(arguments) if a == "--disable"}
        self.assertEqual(on, set(bridge.CODEX_DRAW))
        self.assertEqual(off, set(bridge.CODEX_OFF) - on)
        self.assertFalse(Path(folder).exists())

    def test_other_tools_and_missing_pictures(self):
        self.refuse_drawing("tool_use", [BEGIN, used("shell")])
        self.assertFalse(self.made.exists(), "The picture is deleted after a failure")
        self.refuse_drawing("no_image", [BEGIN, DONE], picture=None)
        self.refuse_drawing("no_image", [DONE])
        outside = {"type": "thread.started", "thread_id": "../../secret"}
        self.refuse_drawing("incomplete", [outside, DONE])

    def test_invalid_drawings_start_nothing(self):
        for changes in (
            {"images": []},
            {"images": ["no base64!"]},
            {"images": [base64.b64encode(b"<svg>").decode()]},
            {"images": [None]},
            {"images": ["iVBORw0KGgo="] * 5},
            {"kind": "claude_cli"},
            {"timeout": 9999},
        ):
            with self.subTest(changes):
                self.refuse_drawing("invalid_request", [BEGIN], **changes)
        self.assertFalse((self.folder / "seen.json").exists())


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.server = bridge.Server(("127.0.0.1", 0), bridge.Handler)
        self.server.token = TOKEN
        Thread(target=self.server.serve_forever).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, token=TOKEN):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}{path}",
            data=body,
            headers={"Authorization": f"Bearer {token}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_token_is_required_everywhere(self):
        with patch("bridge.generate") as generate:
            for path, body in (("/health", None), ("/generate", b"{}"), ("/stop", b"")):
                with self.subTest(path):
                    self.assertEqual(self.call(path, body, "wrong")[0], 401)
        generate.assert_not_called()
        self.assertEqual(self.call("/health"), (200, {"ok": True}))

    def test_bodies_and_codes(self):
        with patch("bridge.generate", side_effect=bridge.Failure("auth")):
            with self.assertLogs("bridge", "INFO") as logs:
                answer = self.call("/generate", b'{"prompt": "PrivateText"}')
            self.assertEqual(answer, (200, {"error": "auth"}))
            self.assertNotIn("PrivateText", str(logs.output))
            for body in (b"[]", b"nonsense", b"x" * (bridge.MAX_REQUEST + 1)):
                self.assertEqual(self.call("/generate", body)[0], 400)
        with patch("bridge.draw", return_value={"image": "x"}):
            body = json.dumps({"images": "x" * bridge.MAX_REQUEST}).encode()
            self.assertEqual(self.call("/draw", body), (200, {"image": "x"}))
        self.assertEqual(self.call("/other", b"{}")[0], 404)
        self.assertEqual(self.call("/models/bash")[1], {"error": "invalid_request"})

    def test_listens_on_this_computer_only(self):
        self.assertEqual(bridge.HOST, "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
