"""FIX-01 & FIX-04 Security RBAC, JWT Auth, Risk Clamp & IP Shield Tests."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.auth import clear_role_cache, create_hs256_jwt
from src.api.main import app
from src.meridix.platform_store import MeridixPlatformStore

TEST_JWT_SECRET = "meridix-unit-test-jwt-secret-2026"


def _make_token(sub: str, role: str, email: str = "user@meridix.io") -> str:
    return create_hs256_jwt(
        {
            "sub": sub,
            "email": email,
            "aud": "authenticated",
            "exp": int(time.time()) + 3600,
            "app_metadata": {"role": role},
        },
        TEST_JWT_SECRET,
    )


def test_rbac_kill_switch_overview_ip_shield_and_risk_clamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "rbac.sqlite3"
    monkeypatch.setenv("MERIDIX_DB_PATH", str(db_path))
    monkeypatch.setenv("SUPABASE_JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("MERIDIX_DEV_AUTH_BYPASS", "false")
    clear_role_cache()

    store = MeridixPlatformStore(db_path=db_path)
    trader = store.create_user(email="pro@meridix.io", role="TRADER_PRO")
    trader_tok = _make_token(trader["id"], "TRADER_PRO", "pro@meridix.io")
    admin_tok = _make_token("owner-super-admin", "SUPER_ADMIN", "owner@meridix.io")

    client = TestClient(app)

    # 1. No token -> 401 Unauthorized on kill-switch & overview
    assert client.post("/api/v1/meridix/admin/kill-switch", json={"active": True}).status_code == 401
    assert client.get("/api/v1/meridix/overview").status_code == 401

    # 2. TRADER_PRO token -> 403 Forbidden on admin endpoints
    hdr_pro = {"Authorization": f"Bearer {trader_tok}"}
    assert client.post("/api/v1/meridix/admin/kill-switch", json={"active": True}, headers=hdr_pro).status_code == 403
    assert client.get("/api/v1/meridix/admin/revenue", headers=hdr_pro).status_code == 403

    # 3. TRADER_PRO overview -> 200 OK with ZERO internal admin/IP keys
    ov_res = client.get("/api/v1/meridix/overview", headers=hdr_pro)
    assert ov_res.status_code == 200
    ov = ov_res.json()
    for forbidden_key in ("revenue", "stats", "playbooks", "weights", "builder_revenue"):
        assert forbidden_key not in ov
    assert ov["recent_lessons"] == []

    # 4. Unsafe risk_per_trade_pct=15.0 -> 422 Unprocessable Entity (FIX-04)
    bad_cfg = client.post(
        "/api/v1/meridix/bot/config",
        json={"bot_enabled": False, "risk_per_trade_pct": 15.0, "max_leverage": 3},
        headers=hdr_pro,
    )
    assert bad_cfg.status_code == 422

    # 5. SUPER_ADMIN token -> 200 OK on kill-switch & admin revenue
    hdr_admin = {"Authorization": f"Bearer {admin_tok}"}
    ks_res = client.post(
        "/api/v1/meridix/admin/kill-switch",
        json={"active": False, "reason": "RBAC unit test"},
        headers=hdr_admin,
    )
    assert ks_res.status_code == 200
    assert client.get("/api/v1/meridix/admin/revenue", headers=hdr_admin).status_code == 200
