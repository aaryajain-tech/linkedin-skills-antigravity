"""Authenticated encryption for OAuth tokens at rest (AES-256-GCM).

Encryption keys are supplied via environment configuration (`TOKEN_ENCRYPTION_KEY`),
never stored in the SQLite database, and never written to Git or logs.
"""
from __future__ import annotations

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY_BYTES = 32
_NONCE_BYTES = 12
_PREFIX = "v1"


class CryptoError(ValueError):
    """Raised when encryption keys or ciphertext fail validation."""


def generate_encryption_key() -> str:
    """Generate a URL-safe base64-encoded 256-bit key."""
    return base64.urlsafe_b64encode(os.urandom(_KEY_BYTES)).decode("ascii")


def _decode_key(encoded_key: str) -> bytes:
    cleaned = (encoded_key or "").strip()
    if not cleaned:
        raise CryptoError("TOKEN_ENCRYPTION_KEY cannot be empty.")
    try:
        raw = base64.urlsafe_b64decode(cleaned.encode("ascii"))
    except (ValueError, binascii.Error, UnicodeEncodeError) as exc:
        raise CryptoError("TOKEN_ENCRYPTION_KEY must be valid URL-safe base64.") from exc
    if len(raw) != _KEY_BYTES:
        raise CryptoError(f"TOKEN_ENCRYPTION_KEY must decode to {_KEY_BYTES} bytes, got {len(raw)}.")
    return raw


class TokenCipher:
    """AES-256-GCM cipher with Associated Authenticated Data (AAD) context binding."""

    def __init__(self, encoded_key: str):
        self._key = _decode_key(encoded_key)
        self._aesgcm = AESGCM(self._key)

    def __repr__(self) -> str:
        return "TokenCipher(algorithm='AES-256-GCM', key='[REDACTED]')"

    def encrypt(self, plaintext: str, *, context: str = "oauth_token") -> str:
        if not plaintext:
            raise CryptoError("Cannot encrypt an empty token.")
        nonce = os.urandom(_NONCE_BYTES)
        aad = context.encode("utf-8")
        ct = self._aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad)
        return ":".join(
            (
                _PREFIX,
                base64.urlsafe_b64encode(nonce).decode("ascii"),
                base64.urlsafe_b64encode(ct).decode("ascii"),
            )
        )

    def decrypt(self, ciphertext: str, *, context: str = "oauth_token") -> str:
        parts = (ciphertext or "").split(":")
        if len(parts) != 3 or parts[0] != _PREFIX:
            raise CryptoError("Malformed encrypted token envelope.")
        try:
            nonce = base64.urlsafe_b64decode(parts[1].encode("ascii"))
            ct = base64.urlsafe_b64decode(parts[2].encode("ascii"))
        except (ValueError, binascii.Error, UnicodeEncodeError) as exc:
            raise CryptoError("Corrupted encrypted token encoding.") from exc
        if len(nonce) != _NONCE_BYTES:
            raise CryptoError("Invalid nonce length in encrypted token.")
        try:
            raw = self._aesgcm.decrypt(nonce, ct, context.encode("utf-8"))
        except InvalidTag as exc:
            raise CryptoError("Encrypted token authentication failed (wrong key or tampered data).") from exc
        return raw.decode("utf-8")
