"""Run one program that the digital human wrote, then start over.

The container has no internet, no secrets and no disk that lasts. It answers one
request and exits, and Docker starts a fresh one, so nothing is left from a program.
"""

import base64
import json
import os
import re
import resource
import signal
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

PORT = 8950
SECONDS = 20
MAX_REQUEST = 20_000_000
MAX_FILE = 16_000_000  # Bytes that a program may write to one file.
SHOWN = 6_000  # Bytes of output.
NAME = re.compile(r"[^\W_][\w.\- ()]{0,99}")
PROGRAMS = {".py": ["python"], ".js": ["node"]}


def limits():
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def shorten(data):
    """The start and the end, because an error is usually at the end."""
    if len(data) > SHOWN:
        data = data[: SHOWN // 2] + b"\n[...]\n" + data[-SHOWN // 2 :]
    return data.decode(errors="replace").replace("\0", "")


def run(data, seconds=SECONDS):
    program = PROGRAMS[Path(data["file"]).suffix]
    if data["file"] not in data["files"]:
        raise ValueError
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
        for name, body in data["files"].items():
            if not NAME.fullmatch(name) or ".." in name:
                raise ValueError
            Path(place, name).write_bytes(base64.b64decode(body))
        late = False
        with tempfile.TemporaryFile() as out:
            process = subprocess.Popen(
                [*program, data["file"]],
                cwd=place,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                env={"PATH": os.environ["PATH"], "HOME": place, "LANG": "C.UTF-8"},
                start_new_session=True,
                preexec_fn=limits,
            )
            try:
                process.wait(seconds)
            except subprocess.TimeoutExpired:
                late = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            code = process.wait()
            out.seek(0)
            return {"code": code, "late": late, "out": shorten(out.read())}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 < size <= MAX_REQUEST:
                raise ValueError
            result = run(json.loads(self.rfile.read(size)))
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            result = {"error": "invalid_request"}
        body = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        """Nothing about the work is logged."""


def main():
    HTTPServer(("0.0.0.0", PORT), Handler).handle_request()


if __name__ == "__main__":
    main()
