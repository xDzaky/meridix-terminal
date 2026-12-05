"""MERIDIX Centralized Supabase Auth JWT Verification & RBAC Guards (FIX-01).

Verifies HS256 Supabase Auth JWTs (signature, exp, sub, audience) without fragile external
crypto dependencies, caches user role lookups for 60s, and enforces strict RBAC:
- `get_current_user`: requires valid Bearer JWT (401 on missing/invalid/expired).
- `require_super_admin`: requires `role == 'SUPER_ADMIN'` (and `OWNER_SUPER_ADMIN_UID` if configured) -> 403 otherwise.
- `get_optional_user`: allows read-only Paper Demo access without mutating state.
- Dev bypass ONLY activates if BOTH `ENV=local` AND `MERIDIX_DEV_AUTH_BYPASS=true`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Header, HTTPException

from src.meridix.platform_store import MeridixPlatformStore


@dataclass(frozen=True)
class AuthUser:
    id: str
    email: str
    role: str


_ROLE_CACHE: dict[str, tuple[float, str, str]] = {}
_ROLE_CACHE_TTL_SEC = 60.0


def clear_role_cache() -> None:
    _ROLE_CACHE.clear()


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode((segment + pad).encode("ascii"))


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def create_hs256_jwt(payload: dict[str, Any], secret: str) -> str:
    """Create an HS256 JWT (used by automated RBAC tests & local dev tooling)."""
    header = {"alg": "HS256", "typ": "JWT"}
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def verify_supabase_jwt(token: str, secret: str | None = None) -> dict[str, Any]:
    """Verify HS256 JWT signature, expiration, and subject claim."""
    jwt_secret = (
        secret
        if secret is not None
        else (os.getenv("SUPABASE_JWT_SECRET") or os.getenv("MERIDIX_JWT_SECRET") or "").strip()
    )
    if not jwt_secret:
        raise HTTPException(status_code=401, detail="JWT authentication secret is not configured.")

    parts = token.strip().split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=401, detail="Malformed bearer token.")

    try:
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        sig_bytes = _b64url_decode(parts[2])
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid bearer token encoding.") from exc

    if header.get("alg") != "HS256":
        raise HTTPException(status_code=401, detail="Unsupported JWT algorithm.")

    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    expected_sig = hmac.new(jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(sig_bytes, expected_sig):
        raise HTTPException(status_code=401, detail="Invalid JWT signature.")

    now = time.time()
    exp = payload.get("exp")
    if exp is not None and float(exp) < now:
        raise HTTPException(status_code=401, detail="JWT token has expired.")

    sub = str(payload.get("sub") or "").strip()
    if not sub:
        raise HTTPException(status_code=401, detail="JWT missing subject (sub) claim.")

    aud = payload.get("aud")
    if aud is not None and aud not in ("authenticated", ["authenticated"]):
        raise HTTPException(status_code=401, detail="Invalid JWT audience.")

    return payload


def _is_dev_bypass_enabled() -> bool:
    env_name = (os.getenv("ENV") or os.getenv("APP_ENV") or "production").strip().lower()
    bypass = (os.getenv("MERIDIX_DEV_AUTH_BYPASS") or "false").strip().lower() == "true"
    return env_name == "local" and bypass


def _resolve_role(user_id: str, claims: dict[str, Any]) -> tuple[str, str]:
    now = time.monotonic()
    cached = _ROLE_CACHE.get(user_id)
    if cached and cached[0] > now:
        return cached[1], cached[2]

    store = MeridixPlatformStore()
    profile = store.get_profile(user_id)
    if profile:
        role = str(profile.get("role") or "TRADER_FREE")
        email = str(profile.get("email") or claims.get("email") or "")
    else:
        app_meta = claims.get("app_metadata") if isinstance(claims.get("app_metadata"), dict) else {}
        role = str(app_meta.get("role") or claims.get("meridix_role") or "TRADER_FREE")
        if role not in ("SUPER_ADMIN", "TRADER_PRO", "TRADER_FREE"):
            role = "TRADER_FREE"
        email = str(claims.get("email") or "")

    _ROLE_CACHE[user_id] = (now + _ROLE_CACHE_TTL_SEC, role, email)
    return role, email


async def get_current_user(authorization: str | None = Header(default=None)) -> AuthUser:
    """FastAPI dependency enforcing authenticated Supabase JWT (401 if missing/invalid)."""
    if not authorization or not authorization.lower().startswith("bearer "):
        if _is_dev_bypass_enabled():
            return AuthUser(id="owner-super-admin", email="owner@meridix.io", role="SUPER_ADMIN")
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization Bearer token.")

    token = authorization[7:].strip()
    claims = verify_supabase_jwt(token)
    uid = str(claims["sub"])
    role, email = _resolve_role(uid, claims)
    return AuthUser(id=uid, email=email, role=role)


async def get_optional_user(authorization: str | None = Header(default=None)) -> AuthUser | None:
    """Optional auth dependency for public Paper Demo read-only routes."""
    if not authorization or not authorization.lower().startswith("bearer "):
        if _is_dev_bypass_enabled():
            return AuthUser(id="owner-super-admin", email="owner@meridix.io", role="SUPER_ADMIN")
        return None
    return await get_current_user(authorization=authorization)


async def require_super_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    """Strict RBAC guard for SUPER_ADMIN-only endpoints (Kill-Switch, Revenue, Grant Pro)."""
    owner_uid = (os.getenv("OWNER_SUPER_ADMIN_UID") or "").strip()
    if user.role != "SUPER_ADMIN":
        raise HTTPException(status_code=403, detail="Forbidden: SUPER_ADMIN role required.")
    if owner_uid and user.id != owner_uid:
        raise HTTPException(status_code=403, detail="Forbidden: OWNER_SUPER_ADMIN_UID mismatch.")
    return user
