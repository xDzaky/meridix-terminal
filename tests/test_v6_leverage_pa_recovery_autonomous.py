"""v6 Unit Tests: Leverage/Margin Guard, Context Candlestick Sniper, SL Recovery & Autonomous Survival."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.analytics.sl_recovery import SLRecoveryEngine
from src.core.schemas import AssetSymbol, CandlestickSignal, CertificationReport, LeverageAccountConfig
from src.execution.leverage_margin import LeverageMarginEngine
from src.live.autonomous_guard import AutonomousSurvivalGuard
from src.quant.price_action import compute_weighted_confluence_points, detect_candlestick_pattern


def test_leverage_margin_rp10m_1to200_safety_guarantees() -> None:
    """PRD v6 Sprint 1: Rp10M @ 1:200 XAU CENT_MICRO -> actual risk <= 1.0%, Free Margin >= 70%, Liq >= 3.5x SL."""
    cfg = LeverageAccountConfig(
        initial_balance=10_000_000.0,
        currency="IDR",
        usd_idr_rate=16_000.0,
        xau_account_type="CENT_MICRO_1OZ",
        xau_account_leverage=200,
        btc_account_leverage=10,
        risk_per_trade_pct=1.0,
    )
    eng = LeverageMarginEngine(cfg)
    assert eng.equity_to_usd() == pytest.approx(625.0)

    res_xau = eng.calculate_order_sizing(
        asset=AssetSymbol.XAUUSD,
        entry_price=3600.0,
        stop_loss=3580.0,
        spread_est_price=0.90,
    )
    assert res_xau.allowed is True
    assert res_xau.actual_risk_pct <= 1.01
    assert res_xau.free_margin_pct >= 70.0
    assert res_xau.effective_leverage <= 10.0
    assert res_xau.liquidation_distance_multiple >= 3.5

    # Standard 100oz account blocks 0.01 lot ($20.9 risk = 3.34% > 1.0% on Rp10M)
    eng_std = LeverageMarginEngine(cfg.model_copy(update={"xau_account_type": "STANDARD_100OZ"}))
    res_std = eng_std.calculate_order_sizing(
        asset=AssetSymbol.XAUUSD,
        entry_price=3600.0,
        stop_loss=3580.0,
        spread_est_price=0.90,
    )
    assert res_std.allowed is False
    assert res_std.status == "MIN_LOT_EXCEEDS_RISK"

    # BTC/USDT 10x leverage with Rp10M -> fractional sizing passes all margin & liq gates
    res_btc = eng.calculate_order_sizing(
        asset=AssetSymbol.BTCUSDT,
        entry_price=60_000.0,
        stop_loss=58_800.0,
        spread_est_price=6.0,
    )
    assert res_btc.allowed is True
    assert res_btc.actual_risk_pct <= 1.01
    assert res_btc.free_margin_pct >= 70.0
    assert res_btc.effective_leverage <= 5.0
    assert res_btc.liquidation_distance_multiple >= 3.5


def test_context_gated_candlestick_patterns_and_weighted_confluence() -> None:
    # 1. Bullish Pin Bar at VWAP
    pin = detect_candlestick_pattern(
        o0=3600.0, h0=3602.0, l0=3582.0, c0=3601.5,
        o1=3605.0, h1=3608.0, l1=3598.0, c1=3600.0,
        h2=3610.0, l2=3600.0,
        atr_14=15.0, rvol=1.4,
        key_levels={"VWAP": 3590.0},
    )
    assert pin.pattern == "PIN_BAR"
    assert pin.direction == 1
    assert pin.at_key_level is True
    assert pin.confidence_points >= 15.0

    # 2. Bullish Volume-Confirmed Engulfing
    eng = detect_candlestick_pattern(
        o0=3599.0, h0=3615.0, l0=3598.0, c0=3613.0,
        o1=3610.0, h1=3612.0, l1=3599.0, c1=3600.0,
        h2=3615.0, l2=3605.0,
        atr_14=12.0, rvol=1.45,
        key_levels={"PDL": 3602.0},
    )
    assert eng.pattern == "ENGULFING_VOL"
    assert eng.direction == 1

    # 3. Bearish Displacement + FVG
    disp = detect_candlestick_pattern(
        o0=3600.0, h0=3601.0, l0=3575.0, c0=3577.0,
        o1=3608.0, h1=3610.0, l1=3600.0, c1=3601.0,
        h2=3620.0, l2=3606.0,
        atr_14=14.0, rvol=2.1,
    )
    assert disp.pattern == "DISPLACEMENT_FVG"
    assert disp.direction == -1

    # Weighted Confluence >= 65 for high-quality setup
    pts = compute_weighted_confluence_points(
        side=1, htf_bias=1.0, macro_score=0.4, at_key_level=True, smc_aligned=True,
        candle_sig=pin, rvol=1.4, flow_aligned=True, meta_prob_win=0.65,
    )
    assert pts >= 80.0


def test_sl_recovery_anti_martingale_and_24h_zone_invalidation() -> None:
    rec = SLRecoveryEngine(max_bars_after_sl=3, recovery_risk_mult=0.75)
    t0 = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    rec.register_stop_loss(trade_id=10, side=1, entry_price=3600.0, sl_price=3580.0, bar_index=100, timestamp_utc=t0)

    # 2 bars later: Bullish Pin Bar closes back above SL (3585 > 3580) -> SECOND_CHANCE_SWEEP
    pin_sig = CandlestickSignal(
        pattern="PIN_BAR", direction=1, at_key_level=True, key_level_type="PDL",
        rvol=1.4, wick_ratio=0.72, confidence_points=18.0,
    )
    act = rec.evaluate_bar(
        bar_index=102, timestamp_utc=t0 + timedelta(hours=2),
        bar_high=3588.0, bar_low=3572.0, bar_close=3585.0, atr_14=12.0, candle_sig=pin_sig,
    )
    assert act.recovery_type == "SECOND_CHANCE_SWEEP"
    assert act.direction == 1
    assert act.risk_multiplier <= 0.75  # Strict anti-martingale cap

    # If recovery trade ALSO hits SL -> zone invalidated for 24h (no second recovery!)
    rec.register_stop_loss(
        trade_id=11, side=1, entry_price=3585.0, sl_price=3569.0,
        bar_index=105, timestamp_utc=t0 + timedelta(hours=5), was_recovery_trade=True, atr_14=12.0,
    )
    act2 = rec.evaluate_bar(
        bar_index=106, timestamp_utc=t0 + timedelta(hours=6),
        bar_high=3588.0, bar_low=3568.0, bar_close=3582.0, atr_14=12.0, candle_sig=pin_sig,
    )
    assert act2.recovery_type == "NONE"


def test_autonomous_guard_circuit_breakers_hwm_and_champion_challenger() -> None:
    guard = AutonomousSurvivalGuard(initial_equity_usd=1000.0, base_risk_pct=1.0, max_combined_risk_pct=2.0)
    d1 = datetime(2026, 8, 3, 10, 0, tzinfo=UTC)  # Monday
    d2 = datetime(2026, 8, 4, 10, 0, tzinfo=UTC)  # Tuesday

    # 1. Daily -2.5% -> DAILY_CIRCUIT_BREAKER
    guard.update_equity(975.0, d1)
    dec1 = guard.evaluate_entry("XAU/USD", d1)
    assert dec1.allowed is False
    assert dec1.mode == "DAILY_CIRCUIT_BREAKER"

    # 2. Next day equity at 945 (-5.5% weekly) -> WEEKLY_CIRCUIT_BREAKER
    guard.update_equity(945.0, d2)
    dec2 = guard.evaluate_entry("XAU/USD", d2)
    assert dec2.allowed is False
    assert dec2.mode == "WEEKLY_CIRCUIT_BREAKER"

    # 3. Monthly -10.5% -> AUTO_PAUSE_SAFE_MODE until manual /resume
    d3 = datetime(2026, 8, 10, 10, 0, tzinfo=UTC)  # Next week Monday
    guard.update_equity(895.0, d3)
    dec3 = guard.evaluate_entry("XAU/USD", d3)
    assert dec3.allowed is False
    assert dec3.mode == "AUTO_PAUSE_SAFE_MODE"

    # After manual resume, HWM DD is 10.5% (> 4%) -> risk de-risked to 0.5%
    guard.manual_resume()
    dec4 = guard.evaluate_entry("XAU/USD", d3)
    assert dec4.allowed is True
    assert dec4.hwm_derisk_active is True
    assert dec4.effective_risk_pct == pytest.approx(0.5)

    # Champion-Challenger governance
    champ = CertificationReport(
        asset="XAU/USD", passed_all_gates=True, gate_results={"G1": True},
        oos_profit_factor=1.40, oos_expectancy_r=0.25, stress_2x_cost_pf=1.20,
        param_perturbation_min_pf=1.15, mc_95th_max_dd_pct=14.0, live_ready_verdict="CERTIFIED_FOR_LIVE",
    )
    better = champ.model_copy(update={"oos_profit_factor": 1.62, "mc_95th_max_dd_pct": 12.5})
    worse = champ.model_copy(update={"oos_profit_factor": 1.30})
    assert AutonomousSurvivalGuard.should_promote_challenger(champ, better)[0] is True
    assert AutonomousSurvivalGuard.should_promote_challenger(champ, worse)[0] is False
