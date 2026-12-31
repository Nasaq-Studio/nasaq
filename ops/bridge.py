"""Answer text requests with the owner's Claude Code and Codex subscriptions.

For development on the owner's computer only. The containers cannot use the sign-ins
stored on this computer, so this small service runs the official programs for them.
It never reads the sign-in files and never logs message text.

    python ops/bridge.py start | stop | status | run
"""

import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread, Timer

ROOT = Path(__file__).resolve().parents[1] / ".local"
HOST, PORT = "127.0.0.1", 18081
MAX_REQUEST = 100_000
MAX_OUTPUT = 4_000_000
MAX_SECONDS = 120
WINDOWS = os.name == "nt"
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,119}")
log = logging.getLogger("bridge")

# API keys in the owner's environment would bill an API account, not the subscription.
KEEP = {
    *("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "TEMP"),
    *("TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA"),
    *("PROGRAMDATA", "PROGRAMFILES", "USERNAME", "HOME", "USER", "LANG", "TMPDIR"),
    *("CLAUDE_CONFIG_DIR", "CODEX_HOME"),
}
# Every Codex feature that offers a tool. With code_mode_host off, a tool call fails.
CODEX_OFF = (
    *("shell_tool", "unified_exec", "code_mode_host", "apps", "hooks", "plugins"),
    *("remote_plugin", "browser_use", "browser_use_external", "in_app_browser"),
    *("browser_use_full_cdp_access", "computer_use", "image_generation", "view_image"),
    *("goals", "sleep_tool", "tool_suggest", "workspace_dependencies", "multi_agent"),
    *("skill_mcp_dependency_install", "shell_snapshot", "model_catalog_lookup"),
    "in_app_local_automation",
)
STATUS = {401: "auth", 402: "quota", 403: "auth", 408: "timeout", 429: "rate_limited"}


class Failure(Exception):
    """The message is a code that the app understands."""


def program(name):
    path = shutil.which(name)
    if not path:
        raise Failure("not_installed")
    if path.lower().endswith((".cmd", ".bat", ".ps1")):
        # npm installs a batch wrapper. Run its script directly to avoid a shell.
        script = Path(path).parent / "node_modules/@openai/codex/bin/codex.js"
        node = shutil.which("node")
        if name != "codex" or not script.is_file() or not node:
            raise Failure("not_installed")
        return [node, str(script)]
    return [path]


def claude_command(model, folder):
    return [
        *program("claude"),
        *("-p", "--output-format", "stream-json", "--verbose"),
        *("--tools", "", "--strict-mcp-config", "--setting-sources", ""),
        *("--safe-mode", "--disable-slash-commands", "--no-session-persistence"),
        *("--system-prompt-file", str(folder / "system.txt"), "--model", model),
    ]


def codex_command(model, folder):
    return [
        *program("codex"),
        *("exec", "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules"),
        *("--skip-git-repo-check", "--sandbox", "read-only", "--web-search"),
        *("disabled", "--no-subagents", "--no-read-memories"),
        *("-c", 'approval_policy="never"'),
        *(part for feature in CODEX_OFF for part in ("--disable", feature)),
        *("--cd", str(folder / "empty"), "--model", model, "-"),
    ]


class Claude:
    """Read Claude Code events. Any sign of a tool rejects the whole answer."""

    def __init__(self):
        self.model = ""
        self.started = False
        self.error = ""
        self.answer = None

    def read(self, event):
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            if event.get("tools") != [] or event.get("mcp_servers") != []:
                raise Failure("tool_use")
            if event.get("apiKeySource") != "none":
                raise Failure("auth")  # This would bill an API key.
            self.started = True
            self.model = event.get("model") or ""
        elif kind == "assistant":
            self.error = event.get("error") or self.error
            for block in event["message"]["content"]:
                if block["type"] not in ("text", "thinking", "redacted_thinking"):
                    raise Failure("tool_use")
        elif kind == "user":
            raise Failure("tool_use")
        elif kind == "result":
            self.answer = event

    def finish(self):
        result = self.answer
        if result is None or not self.started:
            raise Failure("incomplete")
        if result.get("is_error"):
            status = result.get("api_error_status")
            if type(status) is int:
                code = "unavailable" if status >= 500 else "invalid_request"
                raise Failure(STATUS.get(status, code))
            raise Failure(classify(f"{self.error} {result.get('result')}"))
        if result.get("stop_reason") == "refusal":
            raise Failure("refused")
        if result.get("subtype") != "success" or result.get("stop_reason") not in (
            "end_turn",
            "stop_sequence",
        ):
            raise Failure("incomplete")
        usage = result.get("usage") or {}
        names = ("input", "cache_creation_input", "cache_read_input")
        return {
            "text": result.get("result"),
            "model": self.model,
            "input_tokens": sum(usage.get(f"{name}_tokens") or 0 for name in names),
            "output_tokens": usage.get("output_tokens"),
        }


class Codex:
    """Read Codex events. Any item other than text rejects the whole answer."""

    def __init__(self):
        self.text = ""
        self.usage = None
        self.error = ""

    def read(self, event):
        kind = event.get("type", "")
        if kind.startswith("item."):
            item = event["item"]
            if item["type"] not in ("agent_message", "reasoning", "error"):
                raise Failure("tool_use")
            if item["type"] == "agent_message" and kind == "item.completed":
                self.text = item["text"]  # The last message is the final answer.
        elif kind == "turn.completed":
            self.usage = event.get("usage") or {}
        elif kind in ("error", "turn.failed"):
            detail = event.get("error") or {}
            message = event.get("message") or detail.get("message")
            self.error = str(message or self.error or "failed")

    def finish(self):
        if self.usage is None:
            raise Failure(classify(self.error) if self.error else "incomplete")
        return {
            "text": self.text,
            "model": "",
            "input_tokens": self.usage.get("input_tokens"),
            "output_tokens": self.usage.get("output_tokens"),
        }


def classify(message):
    """Turn a program's own error text into a code. The text itself is dropped."""
    for code, pattern in (
        ("auth", r"\b401\b|unauthori[sz]ed|authenticat|log ?in|sign ?in"),
        ("rate_limited", r"\b429\b|(usage|rate|session|weekly)[ _]limit"),
        ("quota", r"billing|credit|quota"),
        ("invalid_request", r"\b40[04]\b|model\b.*\b(not|exist)"),
    ):
        if re.search(pattern, message, re.I):
            return code
    return "unavailable"


KINDS = {
    "claude_cli": (claude_command, Claude),
    "codex_cli": (codex_command, Codex),
}


def options():
    """Hidden window on Windows, and a group that can be ended as a whole."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def environment():
    return {name: value for name, value in os.environ.items() if name.upper() in KEEP}


def end(process):
    """End the program and everything it started."""
    if process.poll() is not None:
        return
    if WINDOWS:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
            **options(),
        )
    else:
        os.killpg(process.pid, 9)


def execute(command, text, reader, seconds, folder, errors):
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=errors,
        cwd=folder,
        env=environment(),
        **options(),
    )
    expired = []

    def expire():
        expired.append(True)
        end(process)

    def send():
        try:
            with process.stdin as stream:
                stream.write(text.encode())
        except OSError:
            pass  # The program ended early. Its output explains why.

    timer = Timer(seconds, expire)
    timer.start()
    sender = Thread(target=send, daemon=True)
    sender.start()
    size = 0
    try:
        for line in process.stdout:
            size += len(line)
            if size > MAX_OUTPUT:
                raise Failure("incomplete")
            if line.strip():
                reader.read(json.loads(line))
        process.wait()
        if expired:
            raise Failure("timeout")
        if not size:
            # Codex reports a missing sign-in only here. The text is not kept.
            errors.seek(0)
            raise Failure(classify(errors.read(20_000).decode(errors="replace")))
        return reader.finish()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Failure("timeout" if expired else "incomplete") from None
    finally:
        timer.cancel()
        end(process)
        process.wait()
        sender.join(5)
        process.stdout.close()


def generate(request):
    kind, model = request.get("kind"), request.get("model")
    system, prompt = request.get("system"), request.get("prompt")
    seconds = request.get("timeout")
    if (
        kind not in KINDS
        or not isinstance(model, str)
        or not MODEL.fullmatch(model)
        or not isinstance(system, str)
        or not isinstance(prompt, str)
        or not prompt.strip()
        or type(seconds) not in (int, float)
        or not 0 < seconds <= MAX_SECONDS
    ):
        raise Failure("invalid_request")
    build, reader = KINDS[kind]
    with tempfile.TemporaryDirectory(
        prefix="nasaq-bridge-", ignore_cleanup_errors=True
    ) as name:
        folder = Path(name)
        (folder / "empty").mkdir()
        if kind == "claude_cli":
            # A file keeps the text out of the computer's list of running programs.
            (folder / "system.txt").write_text(system, encoding="utf-8")
        else:
            prompt = f"{system}\n\n{prompt}"
        with (folder / "errors.txt").open("w+b") as errors:
            command = build(model, folder)
            return execute(command, prompt, reader(), seconds, folder / "empty", errors)


def list_models(kind):
    if kind == "claude_cli":
        program("claude")
        return ["fable", "haiku", "opus", "sonnet"]
    if kind != "codex_cli":
        raise Failure("invalid_request")
    try:
        result = subprocess.run(
            [*program("codex"), "debug", "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            env=environment(),
            check=True,
            **options(),
        )
        rows = json.loads(result.stdout)["models"]
        return sorted(row["slug"] for row in rows if row.get("visibility") == "list")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise Failure("unavailable") from None


def token():
    return (ROOT / "bridge_token").read_text(encoding="ascii").strip()


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    one_at_a_time = Lock()

    def answer(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        given = self.headers.get("Authorization", "").encode()
        if hmac.compare_digest(given, f"Bearer {self.server.token}".encode()):
            return True
        self.answer(401, {"error": "denied"})
        return False

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/health":
            return self.answer(200, {"ok": True})
        self.attempt(
            lambda: {"models": list_models(self.path.removeprefix("/models/"))}
        )

    def do_POST(self):
        if not self.allowed():
            return
        if self.path == "/stop":
            self.answer(200, {"ok": True})
            return Thread(target=self.server.shutdown).start()
        if self.path != "/generate":
            return self.answer(404, {"error": "invalid_request"})
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 < size <= MAX_REQUEST:
                raise ValueError
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict):
                raise ValueError
        except ValueError:
            return self.answer(400, {"error": "invalid_request"})

        def call():
            # A short wait lets a chat message and a queued draft both succeed.
            if not self.one_at_a_time.acquire(timeout=15):
                raise Failure("busy")
            try:
                return generate(request)
            finally:
                self.one_at_a_time.release()

        self.attempt(call)

    def attempt(self, call):
        started = time.monotonic()
        try:
            data, code = call(), "ok"
        except Failure as exc:
            code = str(exc)
            data = {"error": code}
        except OSError:
            data, code = {"error": "unavailable"}, "unavailable"
        log.info("%s %s %.1fs", self.path[:40], code, time.monotonic() - started)
        try:
            self.answer(200, data)
        except OSError:
            log.info("The app stopped waiting.")

    def log_message(self, *args):
        """Requests are logged above, without addresses or text."""


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WINDOWS  # On Windows this would allow two servers.


def ask(path, method="GET"):
    request = urllib.request.Request(
        f"http://{HOST}:{PORT}{path}",
        method=method,
        headers={"Authorization": f"Bearer {token()}"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=3) as response:
            return response.status == 200
    except urllib.error.HTTPError:
        raise SystemExit(f"Port {PORT} is used by another program.") from None
    except OSError:
        return False


def wait_until(running):
    for _ in range(50):
        if ask("/health") is running:
            return True
        time.sleep(0.2)
    return False


def stop():
    if ask("/stop", "POST") and not wait_until(False):
        raise SystemExit("The subscription bridge did not stop.")


def start():
    stop()
    flags = {"start_new_session": True}
    if WINDOWS:
        flags = {
            "creationflags": subprocess.CREATE_NO_WINDOW
            | subprocess.CREATE_NEW_PROCESS_GROUP
        }
    with (ROOT / "bridge.log").open("ab") as output:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "run"],
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            cwd=ROOT,
            **flags,
        )
    if not wait_until(True):
        raise SystemExit("The bridge did not start. See .local/bridge.log.")
    print("Subscription bridge is running. It stops when you sign out or restart.")


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    server = Server((HOST, PORT), Handler)
    server.token = token()
    if len(server.token) < 20:
        raise SystemExit("Invalid bridge token.")
    log.info("Listening on %s:%s", HOST, PORT)
    server.serve_forever()
    server.server_close()


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "status":
        print("running" if ask("/health") else "stopped")
    elif action in ("start", "stop", "run"):
        {"start": start, "stop": stop, "run": run}[action]()
    else:
        raise SystemExit(__doc__)
