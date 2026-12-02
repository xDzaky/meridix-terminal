"""v5 Unit Tests: Loss Autopsy, Meta-Labeler (Purged K-Fold), XAUAlphaV3, Drift Watchdog & 6-Gate Cert."""

from __future__ import annotations

import numpy as np
import pytest

from src.analytics.drift_watchdog import LiveDriftWatchdog
from src.analytics.loss_autopsy import analyze_trade_excursion, summarize_loss_autopsy
from src.backtest.certification import evaluate_six_gate_certification, monte_carlo_reshuffle_max_dd_95th
from src.core.schemas import AssetSymbol, CapitalConfig, LossAutopsyRecord
from src.data_lake.loader_duckdb import get_data_lake
from src.execution.capital_sizer import CapitalSizer
from src.quant.meta_labeler import MetaLabeler, purged_kfold_splits
from src.strategies.xau_alpha_v3 import XAUAlphaV3


def test_loss_autopsy_four_failure_buckets() -> None:
    # 1. Wick Stop-Hunt (SL hit, then price rallied +2.0R within 12 bars)
    r_wick = analyze_trade_excursion(
        trade_id=1,
        asset="XAU/USD",
        setup_name="XAU_SWEEP_SMT",
        side="LONG",
        exit_reason="SL",
        entry_price=3600.0,
        sl_price=3580.0,
        realized_r=-1.0,
        highs_during=np.array([3605.0, 3602.0]),
        lows_during=np.array([3595.0, 3578.0]),
        highs_post_12=np.array([3610.0, 3645.0]),
        lows_post_12=np.array([3585.0, 3605.0]),
    )
    assert r_wick.failure_bucket == "SL_WICK_STOPHUNT"
    assert r_wick.post_sl_mfe_12bars_r >= 2.0

    # 2. Profit Giveback (MFE >= +0.85R then stopped out)
    r_give = analyze_trade_excursion(
        trade_id=2,
        asset="XAU/USD",
        setup_name="XAU_BREAKOUT",
        side="LONG",
        exit_reason="SL",
        entry_price=3600.0,
        sl_price=3580.0,
        realized_r=-1.0,
        highs_during=np.array([3620.0, 3610.0]),
        lows_during=np.array([3599.0, 3579.0]),
        highs_post_12=np.array([3585.0]),
        lows_post_12=np.array([3570.0]),
    )
    assert r_give.failure_bucket == "SL_PROFIT_GIVEBACK"
    assert r_give.mfe_r >= 1.0

    # 3. Adverse Regime (immediate wrong direction, no recovery)
    r_adv = analyze_trade_excursion(
        trade_id=3,
        asset="BTC/USDT",
        setup_name="BTC_TREND_V2",
        side="LONG",
        exit_reason="SL",
        entry_price=60000.0,
        sl_price=59000.0,
        realized_r=-1.0,
        highs_during=np.array([60100.0, 59500.0]),
        lows_during=np.array([59800.0, 58900.0]),
        highs_post_12=np.array([59200.0, 59100.0]),
        lows_post_12=np.array([58500.0, 58000.0]),
    )
    assert r_adv.failure_bucket == "SL_ADVERSE_REGIME"

    # 4. Spread / News Shock
    r_shock = analyze_trade_excursion(
        trade_id=4,
        asset="XAU/USD",
        setup_name="XAU_SWING_4H",
        side="SHORT",
        exit_reason="SL",
        entry_price=3600.0,
        sl_price=3620.0,
        realized_r=-1.0,
        highs_during=np.array([3625.0]),
        lows_during=np.array([3598.0]),
        highs_post_12=np.array([3630.0]),
        lows_post_12=np.array([3615.0]),
        spread_multiple=3.0,
    )
    assert r_shock.failure_bucket == "SL_SPREAD_OR_SHOCK"

    summary = summarize_loss_autopsy([r_wick, r_give, r_adv, r_shock])
    assert summary["total_sl_trades"] == 4
    assert summary["wick_stophunt_pct"] == pytest.approx(25.0)
    assert summary["profit_giveback_pct"] == pytest.approx(25.0)
    assert summary["adverse_regime_pct"] == pytest.approx(25.0)
    assert summary["spread_or_shock_pct"] == pytest.approx(25.0)


def test_meta_labeler_purged_kfold_and_bet_sizing() -> None:
    splits = purged_kfold_splits(n_samples=50, n_splits=5, embargo=3)
    assert len(splits) == 5
    for tr, va in splits:
        # Strict embargo verification: no train index within +-3 of validation block
        v_min, v_max = int(va.min()), int(va.max())
        assert not np.any((tr >= v_min - 3) & (tr <= v_max + 3))

    rng = np.random.default_rng(7)
    recs: list[LossAutopsyRecord] = []
    for i in range(80):
        is_good = i % 2 == 0
        recs.append(
            LossAutopsyRecord(
                trade_id=i + 1,
                asset="XAU/USD",
                setup_name="XAU_SWING_4H",
                exit_reason="TP1_TP2" if is_good else "SL",
                realized_r=1.8 if is_good else -1.0,
                mae_r=0.4 if is_good else 1.0,
                mfe_r=2.1 if is_good else 0.1,
                post_sl_mfe_12bars_r=0.0,
                failure_bucket="WIN_OR_BEP" if is_good else "SL_ADVERSE_REGIME",
                entry_features={
                    "adx": float(32.0 + rng.normal(0, 2)) if is_good else float(14.0 + rng.normal(0, 2)),
                    "ker_20": 0.45 if is_good else 0.12,
                    "d_vwap": 0.4 if is_good else 2.2,
                    "rsi": 55.0 if is_good else 74.0,
                    "rvol": 1.6 if is_good else 0.7,
                    "macro_score": 0.45 if is_good else -0.40,
                    "htf_bias": 1.0 if is_good else -0.5,
                    "score_abs": 62.0 if is_good else 32.0,
                },
                actionable_insight="ok",
            )
        )

    ml = MetaLabeler(min_samples=30)
    stats = ml.fit_from_autopsy(recs)
    assert stats["active"] is True
    assert float(stats["oos_auc"]) > 0.85

    pred_good = ml.predict(1, recs[0].entry_features)
    pred_bad = ml.predict(1, recs[1].entry_features)
    assert pred_good.decision in ("FULL_SIZE", "HIGH_CONVICTION")
    assert pred_good.size_multiplier >= 1.0
    assert pred_bad.decision == "VETO"
    assert pred_bad.size_multiplier == 0.0


def test_live_drift_watchdog_triggers_throttle_and_alert() -> None:
    wd = LiveDriftWatchdog(baseline_expectancy_r=0.25, baseline_std_r=0.90, window=20, base_risk_pct=1.0, throttled_risk_pct=0.25)
    # Feed 15 consecutive losing trades (-1.0R) -> must trigger drift alert & 0.25% throttle
    status = wd.evaluate()
    for _ in range(15):
        status = wd.record_trade_r(-1.0)
    assert status.drift_detected is True
    assert status.recommended_risk_pct == pytest.approx(0.25)
    assert status.recalibration_scheduled is True
    assert status.alert_message is not None


def test_six_gate_certification_and_mc_reshuffle() -> None:
    good_rs = [1.8, -1.0, 2.2, 0.5, -1.0, 2.5, 1.4, -1.0] * 12
    dd95 = monte_carlo_reshuffle_max_dd_95th(good_rs, risk_pct_per_trade=1.0, iterations=2000)
    assert 0.0 < dd95 < 20.0

    cert_pass = evaluate_six_gate_certification(
        asset="BTC/USDT",
        real_data_verified=True,
        oos_trades=len(good_rs),
        oos_profit_factor=1.85,
        oos_expectancy_r=0.45,
        oos_max_dd_pct=8.5,
        stress_2x_cost_pf=1.42,
        stress_2x_cost_return_pct=45.0,
        param_perturbation_min_pf=1.55,
        trade_r_multiples=good_rs,
    )
    assert cert_pass.passed_all_gates is True
    assert cert_pass.live_ready_verdict == "CERTIFIED_FOR_LIVE"

    cert_fail = evaluate_six_gate_certification(
        asset="XAU/USD",
        real_data_verified=True,
        oos_trades=50,
        oos_profit_factor=0.92,
        oos_expectancy_r=-0.05,
        oos_max_dd_pct=18.0,
        stress_2x_cost_pf=0.75,
        stress_2x_cost_return_pct=-12.0,
        param_perturbation_min_pf=0.80,
        trade_r_multiples=[-1.0, 0.8] * 25,
    )
    assert cert_fail.passed_all_gates is False
    assert cert_fail.live_ready_verdict == "REJECTED_OVERFIT"


def test_xau_alpha_v3_and_cent_nano_account_guard() -> None:
    # CENT_NANO allows Rp10,000,000 ($625) to trade XAU with $25 SL without micro-lot starvation
    sizer_cent = CapitalSizer(
        CapitalConfig(initial_balance=10_000_000.0, currency="IDR", account_type="CENT_NANO", allow_micro_lot_override=False)
    )
    res = sizer_cent.size_position(AssetSymbol.XAUUSD, entry_price=3600.0, stop_loss=3575.0)
    assert res.allowed is True
    assert res.risk_usd <= 6.30

    lake = get_data_lake()
    bars, _ = lake.load_bars(AssetSymbol.XAUUSD, timeframe="1h", start_date="2026-01-01", end_date="2026-02-01")
    strat = XAUAlphaV3()
    sig = strat.on_bar_close(bars[:220], macro_score=0.35)
    assert sig.asset == AssetSymbol.XAUUSD
    assert "adx" in sig.features_snapshot
