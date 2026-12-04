"""Sprint 2 Acceptance Tests: 5 Hyperliquid Perps Guards, Idempotent CLOID & Reconciler."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from src.meridix.fanout_executor import dispatch_signal_fanout
from src.meridix.hl_perps_guards import (
    check_paxg_weekend_and_spread_guard,
    compute_funding_adjusted_bep,
    enforce_isolated_margin_and_leverage,
    format_hl_price,
    format_hl_size,
    should_tighten_trailing_for_funding,
    sync_xau_to_paxg_basis,
)
from src.meridix.platform_store import MeridixPlatformStore
from src.meridix.reconciler import reconcile_positions


def test_basis_offset_sync_and_wide_basis_block() -> None:
    ok = sync_xau_to_paxg_basis(
        side="LONG",
        xau_entry=3000.0,
        xau_sl=2970.0,  # 1% SL distance
        paxg_live_price=3015.0,  # +0.5% basis (< 1.5%)
    )
    assert ok.allowed is True
    assert abs(ok.paxg_sl - 3015.0 * 0.99) < 1e-6

    blocked = sync_xau_to_paxg_basis(
        side="LONG",
        xau_entry=3000.0,
        xau_sl=2970.0,
        paxg_live_price=3060.0,  # +2.0% basis (> 1.5%)
    )
    assert blocked.allowed is False
    assert "PAXG_BASIS_TOO_WIDE" in blocked.reason


def test_isolated_margin_leverage_cap_and_free_margin_guard() -> None:
    btc_ok = enforce_isolated_margin_and_leverage(
        hl_symbol="BTC", requested_leverage=20, account_equity_usd=1000.0, free_margin_usd=800.0
    )
    assert btc_ok.allowed is True
    assert btc_ok.is_cross is False
    assert btc_ok.effective_leverage == 5  # Capped at 5x for BTC

    low_margin = enforce_isolated_margin_and_leverage(
        hl_symbol="PAXG", requested_leverage=10, account_equity_usd=1000.0, free_margin_usd=600.0
    )
    assert low_margin.allowed is False
    assert "FREE_MARGIN_GUARD" in low_margin.reason


def test_hl_precision_formatting() -> None:
    assert format_hl_price(105432.78, sz_decimals=5) == 105433.0
    assert format_hl_price(64215.6789, sz_decimals=5) == 64216.0
    assert format_hl_price(3124.5678, sz_decimals=3) == 3124.6
    # Always floors size so risk cap is never exceeded
    assert format_hl_size(0.123459, sz_decimals=5) == 0.12345
    assert format_hl_size(1.9999, sz_decimals=3) == 1.999


def test_funding_adjusted_true_bep_and_adverse_funding_tighten() -> None:
    bep = compute_funding_adjusted_bep(
        side="LONG",
        entry_price=60000.0,
        roundtrip_fee_usd=12.0,
        accumulated_funding_usd=8.0,
        qty_remaining=0.1,
        spread_est=5.0,
        atr_14=200.0,
    )
    # 60000 + ((12+8)/0.1 + 5 + 20) = 60225.0
    assert abs(bep - 60225.0) < 1e-6

    assert should_tighten_trailing_for_funding(
        side="LONG", recent_hourly_funding_rates=[0.0006, 0.0007, 0.0008], in_profit=True
    ) is True
    assert should_tighten_trailing_for_funding(
        side="LONG", recent_hourly_funding_rates=[0.0002, 0.0007, 0.0008], in_profit=True
    ) is False


def test_paxg_weekend_and_spread_guard_while_btc_stays_24_7() -> None:
    sat_utc = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)  # Saturday
    assert check_paxg_weekend_and_spread_guard(hl_symbol="PAXG", now_utc=sat_utc).allowed is False
    assert check_paxg_weekend_and_spread_guard(hl_symbol="BTC", now_utc=sat_utc).allowed is True

    wed_utc = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # Wednesday
    assert check_paxg_weekend_and_spread_guard(hl_symbol="PAXG", now_utc=wed_utc, l2_spread_pct=0.0008).allowed is True
    assert check_paxg_weekend_and_spread_guard(hl_symbol="PAXG", now_utc=wed_utc, l2_spread_pct=0.0020).allowed is False


def test_idempotent_cloid_prevents_double_entry_and_reconciler_syncs(tmp_path: Path) -> None:
    store = MeridixPlatformStore(db_path=tmp_path / "guards.sqlite3")
    u = store.create_user(email="pro@meridix.io", role="TRADER_FREE")
    store.connect_non_custodial_wallet(
        user_id=u["id"],
        user_main_address="0xcccccccccccccccccccccccccccccccccccccccc",
        builder_fee_approved=True,
    )
    store.grant_pro_subscription(user_id=u["id"], days=30, amount_usd=29.0, actor_role="SUPER_ADMIN")
    store.update_bot_config(user_id=u["id"], bot_enabled=True, risk_per_trade_pct=2.0, max_leverage=10)

    wed_utc = datetime(2026, 12, 2, 14, 0, tzinfo=UTC)
    r1 = dispatch_signal_fanout(
        store,
        asset="BTC/USDT",
        side="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,
        signal_id="sig-retry-001",
        now_utc=wed_utc,
        equity_lookup=lambda _: 2000.0,
    )
    assert r1[0].status == "EXECUTED"
    assert r1[0].effective_leverage == 5
    assert r1[0].is_cross is False

    # Exact retry with same signal_id -> SKIPPED_DUPLICATE_CLOID (0 double entries!)
    r2 = dispatch_signal_fanout(
        store,
        asset="BTC/USDT",
        side="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,
        signal_id="sig-retry-001",
        now_utc=wed_utc,
        equity_lookup=lambda _: 2000.0,
    )
    assert r2[0].status == "SKIPPED_DUPLICATE_CLOID"

    # Reconciler detects missing Hard SL, then marks CLOSED when flat on exchange
    act_missing_sl = reconcile_positions(
        store,
        {u["id"]: {"positions": {"BTC": {"size": r1[0].qty, "funding_usd": 0.35}}, "open_sl_symbols": set()}},
    )
    assert act_missing_sl[0].action == "REARM_HARD_SL"

    act_closed = reconcile_positions(
        store,
        {u["id"]: {"positions": {}, "open_sl_symbols": set()}},
    )
    assert act_closed[0].action == "MARKED_CLOSED"
    assert store.list_open_positions() == []
