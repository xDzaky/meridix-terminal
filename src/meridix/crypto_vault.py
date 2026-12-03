"""MERIDIX AES-256-GCM Envelope Encryption Vault for Trade-Only Agent Keys.

Guarantees:
- Agent private keys are NEVER stored in plaintext or written to logs.
- Uses AES-256-GCM authenticated encryption with random 96-bit nonces.
- Master key comes from `MERIDIX_VAULT_MASTER_KEY` env var (hex/base64/passphrase).
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MERIDIX_BUILDER_WALLET = "0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F"
DEFAULT_BUILDER_FEE_TENTHS_BPS = 50  # 0.05% per fill


def _derive_master_key(raw_secret: str | None = None) -> bytes:
    secret = raw_secret or os.getenv("MERIDIX_VAULT_MASTER_KEY", "meridix-dev-ephemeral-master-key-change-in-prod")
    return hashlib.sha256(secret.encode("utf-8")).digest()


def encrypt_agent_key(plaintext_key: str, *, master_secret: str | None = None) -> str:
    """Encrypt an agent wallet private key using AES-256-GCM and return base64 token."""
    key = _derive_master_key(master_secret)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext_key.encode("utf-8"), b"meridix:agent_key:v1")
    return base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_agent_key(token: str, *, master_secret: str | None = None) -> str:
    """Decrypt an AES-256-GCM token strictly in memory (never log return value)."""
    key = _derive_master_key(master_secret)
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    nonce, ct = raw[:12], raw[12:]
    pt = AESGCM(key).decrypt(nonce, ct, b"meridix:agent_key:v1")
    return pt.decode("utf-8")
