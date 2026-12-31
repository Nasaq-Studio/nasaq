"""Encryption for provider keys. The master key never enters the database."""

import json

from cryptography.fernet import Fernet, InvalidToken

from nasaq.secrets import secret


class VaultError(Exception):
    """The stored key cannot be used. The message never contains key material."""


def _cipher():
    try:
        return Fernet(secret("provider_key").encode())
    except (OSError, RuntimeError, ValueError):
        raise VaultError("The provider master key is missing or invalid.") from None


def seal(key, kind, base_url):
    # The destination is sealed with the key, so editing base_url in the database
    # cannot send an existing key to another host.
    payload = json.dumps([key, kind, base_url])
    return _cipher().encrypt(payload.encode()).decode("ascii")


def unseal(token, kind, base_url):
    try:
        payload = _cipher().decrypt(token.encode())
    except InvalidToken:
        raise VaultError("The stored key does not match the master key.") from None
    key, sealed_kind, sealed_url = json.loads(payload)
    if (sealed_kind, sealed_url) != (kind, base_url):
        raise VaultError("The stored key belongs to a different destination.")
    return key
