"""Import the signed-in dl CLI's tool key without printing or logging it."""

import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile


def tool_key():
    cli = shutil.which("dl.cmd" if os.name == "nt" else "dl")
    if not cli:
        raise SystemExit("The dl CLI is missing from PATH.")
    try:
        result = subprocess.run(
            [cli, "api-key"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=25,
            env={**os.environ, "NO_COLOR": "1"},
        )
    except (OSError, subprocess.TimeoutExpired):
        raise SystemExit("The dl CLI was unavailable.") from None
    output = result.stdout.decode("utf-8", errors="replace")
    candidates = re.findall(r"(?m)^[ \t]+([A-Za-z0-9._~-]{22,512})[ \t]*\r?$", output)
    if (
        result.returncode
        or len(candidates) != 1
        or not re.search(r"(?m)^\s*base URL\s+https://api\.dl\.new/v1\s*$", output)
    ):
        raise SystemExit("No usable tool key from dl. Check your CLI sign-in.")
    return candidates[0]


if __name__ == "__main__":
    key = tool_key()
    root = Path(__file__).resolve().parents[1] / ".local"
    root.mkdir(mode=0o700, exist_ok=True)
    with NamedTemporaryFile(dir=root, delete=False) as tmp:
        tmp.write(key.encode("ascii"))
    path = Path(tmp.name)
    try:
        if os.name != "nt":
            path.chmod(0o444)  # Private parent directory, readable by web container.
        path.replace(root / "dl_key")
    finally:
        path.unlink(missing_ok=True)
    print("dl key imported. Recreate the web container to load it.")
