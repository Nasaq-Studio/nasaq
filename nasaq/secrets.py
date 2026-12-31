from pathlib import Path


def secret(name):
    value = (Path("/run/secrets") / name).read_text(encoding="ascii").strip()
    if not value:
        raise RuntimeError(f"Empty secret: {name}")
    return value
