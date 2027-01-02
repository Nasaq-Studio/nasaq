"""Talk to the closed container that runs the programs he writes."""

import base64
import json
import time

import requests
from django.conf import settings

TYPES = (".py", ".js")
STARTING = 15  # Seconds. It starts afresh after each program.


class RunnerError(Exception):
    """Nothing could be run."""


def tell(result, full=True):
    """What a model reads about a run. The output is data, because files made it."""
    end = "stopped after 20 seconds" if result["late"] else f"exit {result['code']}"
    return (
        f"{end}, printed {json.dumps(result['out'], ensure_ascii=False)}"
        if full
        else end
    )


def run(name, rows):
    """Run one of his files next to the others. Return its exit code and output."""
    if not settings.RUNNER_URL:
        raise RunnerError
    data = {
        "file": name,
        "files": {r.name: base64.b64encode(bytes(r.body)).decode() for r in rows},
    }
    until = time.monotonic() + STARTING
    while True:
        try:
            with requests.Session() as session:
                session.trust_env = False
                url = f"{settings.RUNNER_URL}/run"
                result = session.post(url, json=data, timeout=(3, 40)).json()
            return {
                "code": int(result["code"]),
                "late": bool(result["late"]),
                "out": str(result["out"])[:8000].replace("\0", ""),
            }
        except requests.ConnectionError:
            if time.monotonic() > until:
                raise RunnerError from None
            time.sleep(1)
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise RunnerError from None
