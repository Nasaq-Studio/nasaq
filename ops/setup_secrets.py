"""Create first-run credentials without overwriting existing ones."""

import base64
import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1] / ".local"
root.mkdir(mode=0o700, exist_ok=True)
# An empty optional secret keeps a fresh installation local-only.
dl_key = root / "dl_key"
if not dl_key.exists():
    dl_key.touch(mode=0o444 if os.name != "nt" else 0o600)
for key in (
    "db_root",
    "app_password",
    "django_key",
    "owner_password",
    "test_password",
    "provider_key",
):
    path = root / key
    if path.exists() and (not path.is_file() or not path.stat().st_size):
        raise SystemExit(f"Invalid credential file: {path}")
    if not path.exists():
        with path.open("x", encoding="ascii") as stream:
            if key == "provider_key":  # Fernet needs 32 bytes with base64 padding.
                value = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
            else:
                value = secrets.token_urlsafe(48 if key == "django_key" else 24)
            stream.write(value)
        # Parent directory is private. Compose mounts individual files by UID.
        if os.name != "nt":
            path.chmod(0o444)
