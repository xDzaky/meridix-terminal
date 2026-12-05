"""MERIDIX Fail-Closed AES-256-GCM Envelope Encryption Vault with Per-User HKDF Subkeys.

Guarantees (SEC-01):
- Zero hardcoded fallback secrets in source code.
- Fail-closed in staging/production: refuses to encrypt/decrypt (raises RuntimeError)
  if `MERIDIX_VAULT_MASTER_KEY` (or `MERIDIX_MASTER_KEY`) is missing or < 32 chars.
- Per-user HKDF-SHA256 subkey derivation (`v2:` prefix) so compromising one user's
  derived subkey never compromises another user's key, enabling zero-downtime key rotation.
- Backward-compatible decryption for legacy `v1` tokens.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MERIDIX_BUILDER_WALLET = "0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F"
DEFAULT_BUILDER_FEE_TENTHS_BPS = 50  # 0.05% per fill

_EPHEMERAL_LOCAL_KEY: bytes | None = None
_AAD_V1 = b"meridix:agent_key:v1"
_AAD_V2 = b"meridix:agent_key:v2"


def _is_local_env() -> bool:
    env = (os.getenv("ENV") or os.getenv("APP_ENV") or "local").strip().lower()
    return env in {"local", "development", "dev"}


def _derive_master_key(raw_secret: str | None = None) -> bytes:
    """Derive 256-bit master key. Strictly fail-closed outside local development."""
    global _EPHEMERAL_LOCAL_KEY
    secret = (
        raw_secret
        if raw_secret is not None
        else (os.getenv("MERIDIX_VAULT_MASTER_KEY") or os.getenv("MERIDIX_MASTER_KEY") or "")
    ).strip()

    if not _is_local_env():
        if not secret or len(secret) < 32:
            raise RuntimeError(
                "MERIDIX_VAULT_MASTER_KEY must be configured with >= 32 characters in non-local environments"
            )
        return hashlib.sha256(secret.encode("utf-8")).digest()

    if not secret:
        # Local development / unit tests only: ephemeral per-process CSPRNG key (never hardcoded in repo)
        if _EPHEMERAL_LOCAL_KEY is None:
            _EPHEMERAL_LOCAL_KEY = os.urandom(32)
        return _EPHEMERAL_LOCAL_KEY

    return hashlib.sha256(secret.encode("utf-8")).digest()


def _derive_user_subkey(master_key: bytes, user_id: str | None) -> bytes:
    """Derive an isolated 256-bit AES subkey per user via HKDF-SHA256."""
    salt = (user_id.strip() if user_id else "global").encode("utf-8")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=_AAD_V2,
    )
    return hkdf.derive(master_key)


def encrypt_agent_key(
    plaintext_key: str,
    *,
    user_id: str | None = None,
    master_secret: str | None = None,
) -> str:
    """Encrypt an agent wallet private key using AES-256-GCM + per-user HKDF subkey (`v2:` prefix)."""
    master_key = _derive_master_key(master_secret)
    subkey = _derive_user_subkey(master_key, user_id)
    nonce = os.urandom(12)
    ct = AESGCM(subkey).encrypt(nonce, plaintext_key.encode("utf-8"), _AAD_V2)
    return "v2:" + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_agent_key(
    token: str,
    *,
    user_id: str | None = None,
    master_secret: str | None = None,
) -> str:
    """Decrypt an AES-256-GCM token strictly in memory (supports `v2:` HKDF and legacy `v1`)."""
    master_key = _derive_master_key(master_secret)
    if token.startswith("v2:"):
        payload = token[3:]
        raw = base64.urlsafe_b64decode(payload.encode("ascii"))
        nonce, ct = raw[:12], raw[12:]
        subkey = _derive_user_subkey(master_key, user_id)
        pt = AESGCM(subkey).decrypt(nonce, ct, _AAD_V2)
        return pt.decode("utf-8")

    # Legacy v1 fallback for zero-downtime key rotation
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    nonce, ct = raw[:12], raw[12:]
    pt = AESGCM(master_key).decrypt(nonce, ct, _AAD_V1)
    return pt.decode("utf-8")
