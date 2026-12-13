"""Encrypted document storage at rest (Fernet; key from the workspace setting ``storage_key``)."""
from __future__ import annotations

import hashlib
from typing import Mapping

from cryptography.fernet import Fernet, InvalidToken


class StorageKeyMissing(RuntimeError):
    pass


def fernet_from_settings(settings: Mapping[str, str]) -> Fernet:
    key = (settings or {}).get("storage_key", "").strip()
    if not key:
        raise StorageKeyMissing(
            "Document storage key is not configured. An admin must set 'storage_key' "
            "(generate one with: python -m creditdesk gen-key). Files are never stored unencrypted.")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise StorageKeyMissing("The configured storage_key is not a valid Fernet key.") from exc


def encrypt(settings: Mapping[str, str], data: bytes) -> tuple[bytes, str]:
    """Return (ciphertext, sha256-of-plaintext)."""
    f = fernet_from_settings(settings)
    return f.encrypt(data), hashlib.sha256(data).hexdigest()


def decrypt(settings: Mapping[str, str], token: bytes) -> bytes:
    f = fernet_from_settings(settings)
    try:
        return f.decrypt(token)
    except InvalidToken as exc:
        raise StorageKeyMissing("Document cannot be decrypted with the current storage_key.") from exc


def new_key() -> str:
    return Fernet.generate_key().decode()
