"""Unit tests for MERIDIX V23 BEP-Gated 6x Pyramid, Smart Adaptive BEP & Flash-Crash Shield."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from src.meridix.platform_store import MeridixPlatformStore


def _make_store(tmp_path: Path) -> tuple[MeridixPlatformStore, str]:
    store = MeridixPlatformStore(db_path=tmp_path / "test_v23.sqlite3")
    user = store.create_user(email="v23@meridix.trade", role="SUPER_ADMIN")
    uid = str(user["id"])
    store.configure_paper_account(user_id=uid, initial_balance_usd=250.0, risk_per_trade_pct=5.0, reset=True)
    return store, uid


def test_bep_gated_6x_pyramid_blocks_slot3_until_bep_then_scales_to_6(tmp_path: Path) -> None:
    store, uid = _make_store(tmp_path)
    t0 = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)

    # Slot 1 opens
    ev1 = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50000.0, direction="BUY", stop_loss=49000.0, tp2=52250.0,
        now_utc=t0, regime="SUPER_TREND", moss_sig=0.4,
    )
    assert any(e["event"] == "PAPER_OPEN" and e["slot"] == "1/6" for e in ev1)

    # Slot 2 opens 1h later (still allowed: max_unbep_slots=2)
    ev2 = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50100.0, direction="BUY", stop_loss=49100.0, tp2=52350.0,
        now_utc=t0 + timedelta(hours=1), regime="SUPER_TREND", moss_sig=0.4,
    )
    assert any(e["event"] == "PAPER_OPEN" and e["slot"] == "2/6" for e in ev2)

    # Slot 3 MUST be blocked while both Slots 1 & 2 are un-BEP'd!
    ev3_blocked = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50150.0, direction="BUY", stop_loss=49150.0, tp2=52400.0,
        now_utc=t0 + timedelta(hours=2), regime="SUPER_TREND", moss_sig=0.4,
    )
    assert not any(e["event"] == "PAPER_OPEN" for e in ev3_blocked)

    # Price moves to +0.60R (50700) -> promotes Slots 1 & 2 to BEP -> Slot 3 now unlocks!
    ev3_ok = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50700.0, direction="BUY", stop_loss=49700.0, tp2=52950.0,
        now_utc=t0 + timedelta(hours=3), regime="SUPER_TREND", atr_ratio=1.5, moss_sig=0.4,
    )
    assert any(e["event"] == "PAPER_OPEN" and e["slot"] == "3/6" for e in ev3_ok)


def test_smart_adaptive_bep_delayed_retest_vs_immediate_and_flash_shock(tmp_path: Path) -> None:
    store, uid = _make_store(tmp_path)
    t0 = datetime(2026, 6, 2, 0, 0, tzinfo=UTC)

    # Open LONG at 50000, SL 49000 (1R = 1000, TP1 = 50280)
    store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50000.0, direction="BUY", stop_loss=49000.0, tp2=52250.0,
        now_utc=t0, regime="TRENDING", moss_sig=0.4,
    )

    # Healthy low-vol trend hits +0.28R (50300) -> Delayed BEP (retest buffer -0.30R = 49700)
    ev_delay = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50300.0, direction="NEUTRAL",
        now_utc=t0 + timedelta(minutes=15), regime="TRENDING", atr_ratio=1.0, vol_z=0.5, moss_sig=0.35,
    )
    assert any(e["event"] == "PAPER_TP1_DELAYED_BEP" for e in ev_delay)

    # Healthy pullback to 49900 (below entry, above 49700 buffer) does NOT kick us out!
    ev_retest = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=49900.0, direction="NEUTRAL",
        now_utc=t0 + timedelta(minutes=30), regime="TRENDING", atr_ratio=1.0, vol_z=0.4, moss_sig=0.25,
    )
    assert not any(e["event"] == "PAPER_CLOSE" for e in ev_retest)

    # Price rallies to +0.58R (50580) -> promotes to Full True BEP
    ev_promo = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50580.0, direction="NEUTRAL",
        now_utc=t0 + timedelta(minutes=45), regime="TRENDING", atr_ratio=1.0, vol_z=0.5, moss_sig=0.3,
    )
    assert any(e["event"] == "PAPER_BEP_PROMOTED" for e in ev_promo)

    # Adverse Flash-Crash Shock hits while in profit (+1.0R = 51000) -> Locks 55% of open profit immediately!
    ev_lock = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=51000.0, direction="NEUTRAL",
        now_utc=t0 + timedelta(hours=1), regime="VOL_SHOCK", is_adverse_long_shock=True,
    )
    assert any(e["event"] == "PAPER_FLASH_PROFIT_LOCK" for e in ev_lock)


def test_vol_shock_blocks_new_entry_and_cuts_losing_unbep_position(tmp_path: Path) -> None:
    store, uid = _make_store(tmp_path)
    t0 = datetime(2026, 6, 3, 0, 0, tzinfo=UTC)

    # VOL_SHOCK blocks new entry
    ev_blk = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50000.0, direction="BUY", stop_loss=49000.0,
        now_utc=t0, regime="VOL_SHOCK",
    )
    assert ev_blk == []

    # Open normally, then sudden adverse volume shock at -0.25R (49750) -> FLASH_SHOCK_CUT before -1.0R SL!
    store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=50000.0, direction="BUY", stop_loss=49000.0,
        now_utc=t0 + timedelta(hours=1), regime="TRENDING",
    )
    ev_cut = store.process_paper_signal_and_prices(
        asset="BTC/USDT", live_price=49750.0, direction="NEUTRAL",
        now_utc=t0 + timedelta(hours=1, minutes=15), regime="VOL_SHOCK", is_adverse_long_shock=True,
    )
    assert any(e["event"] == "PAPER_FLASH_SHOCK_CUT" for e in ev_cut)
