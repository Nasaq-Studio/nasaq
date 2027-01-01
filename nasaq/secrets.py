from pathlib import Path


def secret(name, *, required=True):
    file = Path("/run/secrets") / name
    if not required and not file.exists():
        return None
    value = file.read_text(encoding="ascii").strip()
    if not value:
        raise RuntimeError(f"Empty secret: {name}")
    return value
