"""Sprint 5 Tests: Glass-Box Paywall, Testnet Beta Pass, 4-Light Gate & Month-2 Auto-Expiry."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.auth import clear_role_cache, create_hs256_jwt
from src.api.engine_service import SignalIntelligenceService
from src.api.main import create_app
from src.meridix.fanout_executor import dispatch_signal_fanout
from src.meridix.platform_store import MeridixPlatformStore

JWT_SECRET = "paywall-test-jwt-secret-32-chars-minimum"
VAULT_KEY = "paywall-test-vault-key-32-chars-minimum"


def _make_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    env_name: str = "staging",
    hl_network: str = "testnet",
) -> tuple[TestClient, MeridixPlatformStore, dict[str, str], str]:
    db_file = tmp_path / "meridix_paywall.sqlite3"
    monkeypatch.setenv("MERIDIX_DB_PATH", str(db_file))
    monkeypatch.setenv("ENV", env_name)
    monkeypatch.setenv("HYPERLIQUID_NETWORK", hl_network)
    monkeypatch.setenv("MERIDIX_DEV_AUTH_BYPASS", "false")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("MERIDIX_VAULT_MASTER_KEY", VAULT_KEY)
    monkeypatch.setenv("MERIDIX_ORIGIN_SECRET", "")
    monkeypatch.setenv("REDIS_URL", "")
    clear_role_cache()

    store = MeridixPlatformStore(str(db_file))
    user = store.create_user(email="free@meridix.trade", role="TRADER_FREE")
    token = create_hs256_jwt(
        {"sub": user["id"], "email": "free@meridix.trade", "exp": int(time.time()) + 3600},
        JWT_SECRET,
    )
    svc = SignalIntelligenceService(sqlite_override=":memory:", enable_live_rss=False)
    client = TestClient(create_app(service_override=svc))
    return client, store, {"Authorization": f"Bearer {token}"}, str(user["id"])


def test_paywall_blocks_unsubscribed_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Logged-in user with connected wallet but NO subscription gets locked chart, 402 on PnL/bot, and 0 trades."""
    client, store, headers, uid = _make_env(tmp_path, monkeypatch)

    # Connect & verify wallet, still NO subscription
    store.connect_non_custodial_wallet(
        user_id=uid,
        user_main_address="0x1111111111111111111111111111111111111111",
        builder_fee_approved=True,
        agent_verified=True,
    )

    # 1. Chart history returns locked: true & zero overlays/zones
    r_chart = client.get("/api/v1/chart/history?asset=BTC/USDT&timeframe=1H&limit=50", headers=headers)
    assert r_chart.status_code == 200
    body_chart = r_chart.json()
    assert body_chart["locked"] is True
    assert body_chart["bars"] == []
    assert body_chart["annotations"]["zones"] == []

    # 2. PnL Calendar returns 402 Payment Required
    r_pnl = client.get("/api/v1/meridix/pnl-calendar?year=2026&month=12", headers=headers)
    assert r_pnl.status_code == 402

    # 3. Enabling auto-trade returns 402 Payment Required
    r_bot = client.post(
        "/api/v1/meridix/bot/config",
        json={"bot_enabled": True, "risk_per_trade_pct": 1.0, "max_leverage": 3},
        headers=headers,
    )
    assert r_bot.status_code == 402

    # 4. Fan-out executor opens ZERO trades for unsubscribed wallet
    results = dispatch_signal_fanout(
        store,
        asset="BTC/USDT",
        side="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,
        signal_id="sig-unsub-001",
    )
    assert results == []


def test_testnet_pass_unlocks_dashboard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Activating Free Testnet Pass in staging/testnet unlocks PnL calendar, /me, and bot config."""
    client, store, headers, uid = _make_env(tmp_path, monkeypatch)
    store.connect_non_custodial_wallet(
        user_id=uid,
        user_main_address="0x2222222222222222222222222222222222222222",
        builder_fee_approved=True,
        agent_verified=True,
    )

    r_pass = client.post("/api/v1/meridix/billing/activate-testnet-pass", headers=headers)
    assert r_pass.status_code == 200
    assert r_pass.json()["subscription_active"] is True

    r_me = client.get("/api/v1/meridix/me", headers=headers)
    assert r_me.status_code == 200
    assert r_me.json()["subscription_active"] is True

    r_pnl = client.get("/api/v1/meridix/pnl-calendar?year=2026&month=12", headers=headers)
    assert r_pnl.status_code == 200

    r_bot = client.post(
        "/api/v1/meridix/bot/config",
        json={"bot_enabled": True, "risk_per_trade_pct": 1.0, "max_leverage": 3},
        headers=headers,
    )
    assert r_bot.status_code == 200
    assert r_bot.json()["bot_enabled"] is True


def test_testnet_pass_blocked_in_production_or_mainnet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Free Testnet Pass MUST be rejected with 403 in production or mainnet."""
    client, _store, headers, _uid = _make_env(tmp_path, monkeypatch, env_name="production", hl_network="mainnet")
    r_pass = client.post("/api/v1/meridix/billing/activate-testnet-pass", headers=headers)
    assert r_pass.status_code == 403


def test_month2_expired_subscription_auto_disables_bot_and_blocks_fanout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Month 1 active -> trade executes. Month 2 not renewed -> auto-expires sub, disables bot, ZERO trades."""
    _client, store, _headers, uid = _make_env(tmp_path, monkeypatch)
    store.connect_non_custodial_wallet(
        user_id=uid,
        user_main_address="0x3333333333333333333333333333333333333333",
        builder_fee_approved=True,
        agent_verified=True,
    )
    # Month 1: user buys 30-day Pro subscription & enables bot
    store.grant_pro_subscription(user_id=uid, days=30, amount_usd=39.0, actor_role="SUPER_ADMIN")
    store.update_bot_config(user_id=uid, bot_enabled=True, risk_per_trade_pct=1.0, max_leverage=3)

    month1_now = datetime.now(UTC)
    r_m1 = dispatch_signal_fanout(
        store,
        asset="BTC/USDT",
        side="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,
        signal_id="sig-month1-001",
        now_utc=month1_now,
        equity_lookup=lambda _: 2000.0,
    )
    assert len(r_m1) == 1
    assert r_m1[0].status == "EXECUTED"

    # Month 2 (Day 31): user did NOT renew subscription -> ZERO trades & bot auto-disabled!
    month2_now = month1_now + timedelta(days=31)
    r_m2 = dispatch_signal_fanout(
        store,
        asset="BTC/USDT",
        side="SHORT",
        entry_price=61000.0,
        stop_loss=62000.0,
        signal_id="sig-month2-001",
        now_utc=month2_now,
        equity_lookup=lambda _: 2000.0,
    )
    assert r_m2 == []

    # Verify DB state: subscription EXPIRED, bot_enabled=False, role reverted to TRADER_FREE
    sub = store.get_latest_subscription(uid)
    assert sub is not None and sub["status"] == "EXPIRED"
    prof = store.get_profile(uid)
    assert prof is not None and prof["role"] == "TRADER_FREE"
    ov = store.get_platform_overview(user_id=uid)
    assert ov["bot_config"]["bot_enabled"] is False
