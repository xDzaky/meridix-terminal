"""Red-Team Security & Scaling Automated Test Suite (SEC-01..SEC-06 & SCALE-01)."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient

from src.api.auth import clear_role_cache, create_hs256_jwt
from src.api.engine_service import SignalIntelligenceService
from src.api.main import create_app
from src.core.logging_security import SecretRedactionFilter
from src.meridix.crypto_vault import decrypt_agent_key, encrypt_agent_key
from src.meridix.fanout_executor import dispatch_signal_fanout, dispatch_signal_fanout_async
from src.meridix.platform_store import MeridixPlatformStore

JWT_TEST_SECRET = "redteam-test-jwt-secret-key-at-least-32-chars"
VAULT_TEST_KEY = "redteam-test-vault-master-key-32-chars-min"


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, origin_secret: str = "") -> TestClient:
    db_file = tmp_path / "meridix_redteam.sqlite3"
    monkeypatch.setenv("MERIDIX_DB_PATH", str(db_file))
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("MERIDIX_DEV_AUTH_BYPASS", "false")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", JWT_TEST_SECRET)
    monkeypatch.setenv("MERIDIX_VAULT_MASTER_KEY", VAULT_TEST_KEY)
    monkeypatch.setenv("MERIDIX_ORIGIN_SECRET", origin_secret)
    monkeypatch.setenv("REDIS_URL", "")  # deterministic in-memory limiter for unit tests
    clear_role_cache()

    svc = SignalIntelligenceService(sqlite_override=":memory:", enable_live_rss=False)
    app = create_app(service_override=svc)
    return TestClient(app)


def test_vault_fail_closed_in_prod(monkeypatch: pytest.MonkeyPatch) -> None:
    """SEC-01: Must raise RuntimeError in production when MERIDIX_VAULT_MASTER_KEY is empty or < 32 chars."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("MERIDIX_VAULT_MASTER_KEY", raising=False)
    monkeypatch.delenv("MERIDIX_MASTER_KEY", raising=False)

    with pytest.raises(RuntimeError, match="MERIDIX_VAULT_MASTER_KEY"):
        encrypt_agent_key("0x" + "a" * 64, user_id="user-1")

    monkeypatch.setenv("MERIDIX_VAULT_MASTER_KEY", "too-short")
    with pytest.raises(RuntimeError, match="MERIDIX_VAULT_MASTER_KEY"):
        encrypt_agent_key("0x" + "a" * 64, user_id="user-1")

    # Per-user HKDF isolation check
    monkeypatch.setenv("MERIDIX_VAULT_MASTER_KEY", VAULT_TEST_KEY)
    token_a = encrypt_agent_key("0x" + "1" * 64, user_id="user-a")
    assert token_a.startswith("v2:")
    assert decrypt_agent_key(token_a, user_id="user-a") == "0x" + "1" * 64
    with pytest.raises(InvalidTag):
        decrypt_agent_key(token_a, user_id="user-b")


def test_cors_rejects_evil_pages_dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SEC-02: Attacker-controlled *.pages.dev origin must NOT receive Access-Control-Allow-Origin."""
    client = _make_client(tmp_path, monkeypatch)
    evil = client.options(
        "/api/v1/meridix/overview",
        headers={
            "Origin": "https://evil-phishing.pages.dev",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in {k.lower() for k in evil.headers}

    legit = client.options(
        "/api/v1/meridix/overview",
        headers={
            "Origin": "https://meridix.pages.dev",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert legit.headers.get("access-control-allow-origin") == "https://meridix.pages.dev"


def test_origin_secret_blocks_direct_hit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SEC-03: Direct origin requests without X-Meridix-Origin-Secret return HTTP 403."""
    secret = "super-secret-origin-token-32-chars-minimum"
    client = _make_client(tmp_path, monkeypatch, origin_secret=secret)

    # Without header -> 403 Forbidden
    r_blocked = client.get("/api/v1/meridix/overview")
    assert r_blocked.status_code == 403

    # With wrong header -> 403 Forbidden
    r_wrong = client.get("/api/v1/meridix/overview", headers={"X-Meridix-Origin-Secret": "wrong"})
    assert r_wrong.status_code == 403

    # With valid header -> passes origin gate (reaches JWT auth -> 401)
    r_ok = client.get("/api/v1/meridix/overview", headers={"X-Meridix-Origin-Secret": secret})
    assert r_ok.status_code == 401

    # /api/v1/health stays accessible for local/Docker healthchecks
    r_health = client.get("/api/v1/health")
    assert r_health.status_code == 200


def test_bola_idor_cross_user_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """BOLA/IDOR: User A cannot view or modify User B's bot config or PnL calendar."""
    client = _make_client(tmp_path, monkeypatch)
    store = MeridixPlatformStore(str(tmp_path / "meridix_redteam.sqlite3"))
    u_a = store.create_user(email="a@example.com", role="TRADER_PRO")
    u_b = store.create_user(email="b@example.com", role="TRADER_PRO")
    store.update_bot_config(user_id=u_b["id"], risk_per_trade_pct=1.75, max_leverage=4, bot_enabled=True)

    tok_a = create_hs256_jwt({"sub": u_a["id"], "email": "a@example.com", "exp": int(time.time()) + 3600}, JWT_TEST_SECRET)
    headers_a = {"Authorization": f"Bearer {tok_a}"}

    # Attempt IDOR by supplying user_id=u_b in query/payload
    r_cfg = client.post(
        f"/api/v1/meridix/bot/config?user_id={u_b['id']}",
        json={"user_id": u_b["id"], "risk_per_trade_pct": 0.5, "max_leverage": 2, "bot_enabled": False},
        headers=headers_a,
    )
    assert r_cfg.status_code == 200
    assert r_cfg.json()["user_id"] == u_a["id"]

    # User B's config must remain untouched
    tok_b = create_hs256_jwt({"sub": u_b["id"], "email": "b@example.com", "exp": int(time.time()) + 3600}, JWT_TEST_SECRET)
    ov_b = client.get("/api/v1/meridix/overview", headers={"Authorization": f"Bearer {tok_b}"}).json()
    assert float(ov_b["bot_config"]["risk_per_trade_pct"]) == pytest.approx(1.75)
    assert int(ov_b["bot_config"]["max_leverage"]) == 4


def test_rate_limiter_enforces_429(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SEC-04: Sensitive endpoint (/bot/config) enforces 10 req/min and returns HTTP 429 on 11th+."""
    client = _make_client(tmp_path, monkeypatch)
    store = MeridixPlatformStore(str(tmp_path / "meridix_redteam.sqlite3"))
    u_rl = store.create_user(email="rl@example.com", role="TRADER_PRO")
    tok = create_hs256_jwt({"sub": u_rl["id"], "email": "rl@example.com", "exp": int(time.time()) + 3600}, JWT_TEST_SECRET)
    headers = {"Authorization": f"Bearer {tok}"}

    statuses = []
    for _ in range(15):
        resp = client.post(
            "/api/v1/meridix/bot/config",
            json={"risk_per_trade_pct": 1.0, "max_leverage": 2, "bot_enabled": False},
            headers=headers,
        )
        statuses.append(resp.status_code)

    assert statuses[:10] == [200] * 10
    assert all(code == 429 for code in statuses[10:])


def test_asset_whitelist_blocks_altcoin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SEC-06: Hard whitelist allows only BTC & PAXG; illiquid altcoins/memecoins are rejected."""
    monkeypatch.setenv("MERIDIX_VAULT_MASTER_KEY", VAULT_TEST_KEY)
    store = MeridixPlatformStore(str(tmp_path / "meridix_wl.sqlite3"))

    res = dispatch_signal_fanout(
        store,
        asset="MEMECOIN/USDT",
        side="LONG",
        entry_price=0.001,
        stop_loss=0.0009,
    )
    assert len(res) == 1
    assert res[0].status == "BLOCKED_ASSET_WHITELIST"


def test_log_redaction_no_secrets() -> None:
    """SEC-01: SecretRedactionFilter redacts 64-hex private keys, JWTs, and Bearer headers."""
    flt = SecretRedactionFilter()
    fake_priv = "0x" + "deadbeef" * 8
    fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyMSJ9.abcdef1234567890"
    rec = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg=f"Failed signing with key={fake_priv} Authorization: Bearer {fake_jwt}",
        args=(),
        exc_info=None,
    )
    assert flt.filter(rec) is True
    assert fake_priv not in rec.msg
    assert fake_jwt not in rec.msg
    assert "[REDACTED]" in rec.msg


def test_landing_zero_cdn_tailwind() -> None:
    """SEC-05: Built landing.html must NOT load cdn.tailwindcss.com and must ship static landing.css + _headers."""
    dist_dir = Path("dashboard/dist")
    landing_html = (dist_dir / "landing.html").read_text(encoding="utf-8")
    assert "cdn.tailwindcss.com" not in landing_html
    assert ('href="/landing.css"' in landing_html) or ('href="/assets/terminal.css"' in landing_html)
    assert (dist_dir / "landing.css").is_file()
    assert (dist_dir / "landing.css").stat().st_size > 1000
    headers_txt = (dist_dir / "_headers").read_text(encoding="utf-8")
    assert "Content-Security-Policy:" in headers_txt


def test_fanout_500_subscribers_dry_run_benchmark() -> None:
    """SCALE-01: Async Semaphore(20) + Hyperliquid Token-Bucket dispatches 500 users with unique cloids."""
    subs = [{"user_id": f"user-{i:04d}"} for i in range(500)]
    t0 = time.monotonic()
    out = asyncio.run(
        dispatch_signal_fanout_async(
            subs,
            asset="BTC/USDT",
            side="LONG",
            entry_price=65000.0,
            stop_loss=64000.0,
            signal_id="bench-sig-500",
            max_concurrency=20,
            max_weight_per_min=900,
        )
    )
    elapsed_ms = (time.monotonic() - t0) * 1000
    assert len(out) == 500
    assert all(r["status"] == "EXECUTED_DRY_RUN" for r in out)
    assert len({r["cloid"] for r in out}) == 500
    assert elapsed_ms < 2000.0
