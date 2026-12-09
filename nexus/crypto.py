"""At-rest encryption for sensitive text (transcripts, chat history).

Uses Fernet (AES-128-CBC + HMAC-SHA256) from `cryptography`.
The key is kept in the OS credential store via `keyring` (Windows Credential
Manager / macOS Keychain). If no keyring backend exists, it falls back to a key
file inside the data directory (protected by your OS account; enable BitLocker
or FileVault for full-disk protection).

Encrypted values are stored as text prefixed with ``enc:v1:`` so plaintext and
ciphertext can coexist (e.g. after toggling NEXUS_ENCRYPT).
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)
PREFIX = "enc:v1:"
KEYRING_SERVICE = "nexus-ai"
KEYRING_USER = "data-key"


def _load_or_create_key(home: Path, use_keyring: bool = True) -> bytes:
    key_file = home / ".nexus.key"
    if key_file.exists():
        return key_file.read_bytes().strip()
    if use_keyring:
        try:
            import keyring
            from keyring.backends import fail

            if not isinstance(keyring.get_keyring(), fail.Keyring):
                existing = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
                if existing:
                    return existing.encode()
                key = Fernet.generate_key()
                keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key.decode())
                log.info("Encryption key stored in OS credential store.")
                return key
        except Exception as exc:  # pragma: no cover - backend specific
            log.warning("keyring unavailable (%s); using key file", exc)
    key = Fernet.generate_key()
    home.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(key)
    try:
        os.chmod(key_file, 0o600)
    except OSError:  # pragma: no cover - Windows
        pass
    log.info("Encryption key stored in %s (back this file up!)", key_file)
    return key


class Cipher:
    def __init__(self, home: Path, enabled: bool = True, use_keyring: bool = True):
        self.enabled = enabled
        self._f = Fernet(_load_or_create_key(home, use_keyring)) if enabled else None

    def encrypt(self, text: str | None) -> str | None:
        if text is None or not self.enabled:
            return text
        return PREFIX + self._f.encrypt(text.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str | None) -> str | None:
        if value is None or not value.startswith(PREFIX):
            return value
        if self._f is None:
            return "[encrypted - enable NEXUS_ENCRYPT to read]"
        try:
            return self._f.decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
        except InvalidToken:
            log.error("Could not decrypt a value (wrong key?)")
            return "[unreadable - encryption key mismatch]"
