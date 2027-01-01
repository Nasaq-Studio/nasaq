"""Create first-run credentials without overwriting existing ones."""

import base64
import os
import secrets
from pathlib import Path

LONG = ("django_key", "auth_admin_key", "auth_secret_key", "auth_client")
root = Path(__file__).resolve().parents[1] / ".local"
root.mkdir(mode=0o700, exist_ok=True)
(root / "backups").mkdir(mode=0o700, exist_ok=True)
for key in (
    "db_root",
    "app_password",
    "django_key",
    "owner_password",
    "test_password",
    "provider_key",
    "bridge_token",
    "browser_token",
    # Idenplane. Losing auth_secret_key or auth_salt makes its stored secrets unreadable.
    "auth_db",
    "auth_admin_key",
    "auth_admin_password",
    "auth_secret_key",
    "auth_salt",
    "auth_client",
):
    path = root / key
    if path.exists() and (not path.is_file() or not path.stat().st_size):
        raise SystemExit(f"Invalid credential file: {path}")
    if not path.exists():
        with path.open("x", encoding="ascii") as stream:
            if key == "provider_key":  # Fernet needs 32 bytes with base64 padding.
                value = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
            else:
                value = secrets.token_urlsafe(48 if key in LONG else 24)
            stream.write(value)
        # Parent directory is private. Compose mounts individual files by UID.
        if os.name != "nt":
            path.chmod(0o444)
