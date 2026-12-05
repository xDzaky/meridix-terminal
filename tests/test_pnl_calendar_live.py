"""FIX-03 Live PnL Calendar Per-User Isolation & Public Track Record Tests."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.auth import clear_role_cache, create_hs256_jwt
from src.api.main import app
from src.meridix.platform_store import MeridixPlatformStore

TEST_JWT_SECRET = "meridix-pnl-cal-test-secret"


def _tok(uid: str, role: str = "TRADER_PRO") -> str:
    return create_hs256_jwt(
        {"sub": uid, "aud": "authenticated", "exp": int(time.time()) + 3600, "app_metadata": {"role": role}},
        TEST_JWT_SECRET,
    )


def test_pnl_calendar_isolates_per_user_and_deducts_funding_and_fees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "pnl.sqlite3"
    monkeypatch.setenv("MERIDIX_DB_PATH", str(db_path))
    monkeypatch.setenv("SUPABASE_JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("MERIDIX_DEV_AUTH_BYPASS", "false")
    clear_role_cache()

    store = MeridixPlatformStore(db_path=db_path)
    user_a = store.create_user(email="a@meridix.io", role="TRADER_PRO")
    store.grant_pro_subscription(user_id=user_a["id"], days=30, amount_usd=39.0, actor_role="SUPER_ADMIN")
    user_b = store.create_user(email="b@meridix.io", role="TRADER_PRO")

    # Insert 3 CLOSED positions for User A (2 wins on Dec 2, 1 loss on Dec 3) and 1 for User B
    with store._connect() as conn:
        rows = [
            ("p1", user_a["id"], "BTC/USDT", "BTC", "c1", "LONG", "CLOSED", 60000, 59000, 0.1, 0.0, 2.0, 120.0, 3.0, "TP2", "2026-12-02T08:00:00+00:00", "2026-12-02T12:00:00+00:00"),
            ("p2", user_a["id"], "XAU/USD", "PAXG", "c2", "SHORT", "CLOSED", 3000, 3030, 1.0, 0.0, 1.0, 80.0, 2.0, "TP1", "2026-12-02T14:00:00+00:00", "2026-12-02T16:00:00+00:00"),
            ("p3", user_a["id"], "BTC/USDT", "BTC", "c3", "LONG", "CLOSED", 61000, 60000, 0.1, 0.0, 1.5, -50.0, 2.5, "SL", "2026-12-03T08:00:00+00:00", "2026-12-03T10:00:00+00:00"),
            ("p4", user_b["id"], "BTC/USDT", "BTC", "c4", "LONG", "CLOSED", 60000, 59000, 1.0, 0.0, 0.0, 9999.0, 0.0, "TP2", "2026-12-02T08:00:00+00:00", "2026-12-02T12:00:00+00:00"),
        ]
        conn.executemany(
            """
            INSERT INTO user_positions
            (id, user_id, asset, hl_symbol, cloid, side, state, entry_price, current_sl, qty_initial, qty_remaining,
             accumulated_funding_usd, realized_pnl_usd, builder_fee_paid_usd, exit_reason, opened_at, closed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    client = TestClient(app)
    res = client.get(
        "/api/v1/meridix/pnl-calendar?year=2026&month=12&network=testnet",
        headers={"Authorization": f"Bearer {_tok(user_a['id'])}"},
    )
    assert res.status_code == 200
    d = res.json()
    assert d["source"] == "live_user_positions"
    # User A net: (120 - 2 - 3) + (80 - 1 - 2) + (-50 - 1.5 - 2.5) = 115 + 77 - 54 = 138.0 (User B's 9999 excluded!)
    assert abs(d["total_pnl_usd"] - 138.0) < 1e-6
    assert d["win_days"] == 1
    assert d["loss_days"] == 1
    assert d["best_day"] == 2

    # Public anonymous track record works without auth and exposes no PII or strategy names
    pub = client.get("/api/v1/public/track-record?days=30")
    assert pub.status_code == 200
    assert "total_closed_trades" in pub.json()
    assert "ICT_LIQ_HUNT" not in str(pub.json())
