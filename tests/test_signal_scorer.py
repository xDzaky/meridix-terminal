"""Unit Tests for Composite Signal Scorer, Hard Gates, Blackout Mode, Risk Sizing & Agents."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.agents.graph import MultiAgentSynthesizer
from src.agents.tools import SandboxedConfigReader
from src.core.schemas import (
    AssetSymbol,
    FactorBreakdown,
    MacroCalendarEvent,
    ScoredNewsItem,
    SignalDirection,
)
from src.ingestion.btc_backfill import generate_deterministic_ohlcv
from src.ingestion.cot_cftc import COTSnapshot, compute_gold_fundamental_score, score_cot_percentile
from src.ingestion.macro_fred import (
    MacroState,
    compute_btc_liquidity_subscore,
    compute_gold_macro_subscores,
)
from src.ingestion.news_calendar import evaluate_blackout_window
from src.ingestion.onchain_btc import (
    BTCOnChainState,
    compute_btc_fundamental_score,
    compute_btc_onchain_subscores,
    score_mvrv_zscore,
)
from src.quant.sentiment_finbert import FinancialSentimentEngine
from src.quant.signal_scorer import (
    CompositeSignalScorer,
    TechnicalDiagnostics,
    classify_signal_direction,
)
from src.risk.portfolio_skfolio import compute_portfolio_risk_metrics
from src.risk.position_sizer import ATRPositionSizer


def test_composite_weights_and_hard_gates() -> None:
    scorer = CompositeSignalScorer()
    max_bull_factors = FactorBreakdown(
        trend_score=1.0,
        smc_score=1.0,
        fundamental_score=1.0,
        orderflow_score=1.0,
        momentum_score=1.0,
        kronos_score=1.0,
        news_score=1.0,
    )
    assert scorer.compute_composite_score(AssetSymbol.XAUUSD, max_bull_factors) == 100.0
    assert scorer.compute_composite_score(AssetSymbol.BTCUSDT, max_bull_factors) == 100.0

    # Standard classification when BLACKOUT_MODE == False and HTF aligned
    assert classify_signal_direction(65.0, b_htf=0.6, blackout_active=False) == SignalDirection.STRONG_BUY
    assert classify_signal_direction(42.0, b_htf=0.0, blackout_active=False) == SignalDirection.BUY
    assert classify_signal_direction(20.0, b_htf=1.0, blackout_active=False) == SignalDirection.NEUTRAL
    assert classify_signal_direction(-45.0, b_htf=-0.4, blackout_active=False) == SignalDirection.SELL
    assert classify_signal_direction(-72.0, b_htf=-0.8, blackout_active=False) == SignalDirection.STRONG_SELL

    # Counter-HTF Hard Gate: positive score with negative B_HTF MUST be blocked -> NEUTRAL
    assert classify_signal_direction(78.0, b_htf=-0.5, blackout_active=False) == SignalDirection.NEUTRAL
    assert classify_signal_direction(-75.0, b_htf=0.5, blackout_active=False) == SignalDirection.NEUTRAL

    # BLACKOUT_MODE Hard Gate: overrides even +95 STRONG_BUY to NEUTRAL
    assert classify_signal_direction(95.0, b_htf=1.0, blackout_active=True) == SignalDirection.NEUTRAL
    assert classify_signal_direction(-95.0, b_htf=-1.0, blackout_active=True) == SignalDirection.NEUTRAL


def test_macro_event_blackout_window_boundaries() -> None:
    event_time = datetime(2026, 12, 2, 13, 30, tzinfo=UTC)
    ev = MacroCalendarEvent(
        event_id="cpi-1",
        name="US CPI Release",
        scheduled_utc=event_time,
        blackout_start_utc=event_time - timedelta(minutes=30),
        blackout_end_utc=event_time + timedelta(minutes=15),
    )

    # 31 minutes before -> False
    active, _, _ = evaluate_blackout_window(event_time - timedelta(minutes=31), [ev])
    assert active is False

    # Exactly 30 minutes before -> True
    active, reason, _ = evaluate_blackout_window(event_time - timedelta(minutes=30), [ev])
    assert active is True
    assert reason is not None and "US CPI Release" in reason

    # 15 minutes after -> True
    active, _, _ = evaluate_blackout_window(event_time + timedelta(minutes=15), [ev])
    assert active is True

    # 16 minutes after -> False
    active, _, _ = evaluate_blackout_window(event_time + timedelta(minutes=16), [ev])
    assert active is False


def test_atr_position_sizer_and_correlation_penalty() -> None:
    sizer = ATRPositionSizer(default_equity_usd=100_000.0, base_risk_pct=0.80)

    # Neutral signal produces no RiskPlan
    assert (
        sizer.build_risk_plan(
            asset=AssetSymbol.XAUUSD,
            direction=SignalDirection.NEUTRAL,
            entry_price=2900.0,
            atr_14_h1=10.0,
        )
        is None
    )

    # XAU standard session: d_SL = 1.5 * 10 = 15.0
    plan_xau = sizer.build_risk_plan(
        asset=AssetSymbol.XAUUSD,
        direction=SignalDirection.BUY,
        entry_price=2900.0,
        atr_14_h1=10.0,
        requested_risk_pct=0.80,
        high_ny_volatility=False,
        rolling_corr_30d=0.40,
        same_direction_across_assets=True,
    )
    assert plan_xau is not None
    assert plan_xau.stop_loss == 2885.0
    assert plan_xau.take_profit_1 == 2922.5
    assert plan_xau.take_profit_2 == 2937.5
    assert plan_xau.risk_reward_ratio >= 2.0
    assert plan_xau.correlation_penalty_applied is False

    # High correlation (> 0.65) + same direction -> 30% risk reduction
    plan_penalized = sizer.build_risk_plan(
        asset=AssetSymbol.BTCUSDT,
        direction=SignalDirection.STRONG_BUY,
        entry_price=90_000.0,
        atr_14_h1=500.0,
        requested_risk_pct=1.00,
        rolling_corr_30d=0.78,
        same_direction_across_assets=True,
    )
    assert plan_penalized is not None
    assert plan_penalized.correlation_penalty_applied is True
    assert abs(plan_penalized.suggested_risk_pct - 0.70) < 1e-6
    assert plan_penalized.stop_loss == 89_000.0  # 2.0 * ATR(500)


def test_macro_cot_onchain_and_sentiment_decay_formulas() -> None:
    now = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
    macro = MacroState(
        as_of_utc=now,
        real_yield_10y=1.70,
        real_yield_20d_ago=1.95,  # falling real yield -> bullish XAU
        dxy_broad=120.0,
        dxy_20d_ago=122.5,  # falling USD -> bullish XAU
        fed_funds_rate=4.25,
        cpi_yoy=2.5,
        core_pce_yoy=2.4,
        breakeven_10y=2.3,
        walcl_bn=6900.0,
        wtregen_bn=700.0,
        rrpontsyd_bn=150.0,
        m2_bn=21600.0,
        net_liquidity_28d_ago_bn=5900.0,
    )
    assert macro.net_liquidity_bn == 6050.0  # 6900 - 700 - 150
    f_ry, f_usd = compute_gold_macro_subscores(macro)
    assert f_ry > 0.7
    assert f_usd > 0.7
    assert compute_btc_liquidity_subscore(macro) > 0.5

    # COT crowded extreme (> 0.90) dampens bullish score
    cot_normal = score_cot_percentile(0.75)
    cot_crowded = score_cot_percentile(0.98)
    assert cot_normal > cot_crowded
    cot_snap = COTSnapshot(now, "GOLD", 220_000, 40_000, 500_000, [100_000.0, 180_000.0, 200_000.0])
    assert abs(cot_snap.cot_index_52w - 0.80) < 1e-6
    assert -1.0 <= compute_gold_fundamental_score(f_ry, f_usd, cot_normal) <= 1.0

    # BTC MVRV piecewise zones
    assert score_mvrv_zscore(0.8) == 0.8
    assert score_mvrv_zscore(2.2) == 0.0
    assert score_mvrv_zscore(5.5) == -0.8
    onchain = BTCOnChainState(now, 900.0, 1.8, 0.9, -12_000.0, -1.6)
    f_etf, f_ex, f_mvrv = compute_btc_onchain_subscores(onchain)
    assert compute_btc_fundamental_score(f_etf, f_ex, f_mvrv, 0.6) > 0.5

    # FinBERT exponential decay: 6h old item has half the weight of 0h old item
    sent_engine = FinancialSentimentEngine(use_finbert_weights=False, half_life_hours=6.0)
    fresh = ScoredNewsItem(
        event_id="n1",
        published_utc=now,
        asset=AssetSymbol.XAUUSD,
        source="Kitco",
        source_weight=1.0,
        headline="Bullish breakout",
        prob_positive=0.9,
        prob_negative=0.1,
        prob_neutral=0.0,
        sentiment_score=0.8,
    )
    six_hours_old = ScoredNewsItem(
        event_id="n2",
        published_utc=now - timedelta(hours=6),
        asset=AssetSymbol.XAUUSD,
        source="Kitco",
        source_weight=1.0,
        headline="Bearish selloff",
        prob_positive=0.1,
        prob_negative=0.9,
        prob_neutral=0.0,
        sentiment_score=-0.8,
    )
    # Expected: (0.8 * 1.0 + (-0.8) * 0.5) / (1.0 + 0.5) = 0.4 / 1.5 = 0.266666...
    decayed = sent_engine.aggregate_decayed_sentiment([fresh, six_hours_old], now_utc=now)
    assert abs(decayed - (0.4 / 1.5)) < 1e-6


@pytest.mark.asyncio
async def test_multi_agent_gate_preservation_and_sandbox_security() -> None:
    reader = SandboxedConfigReader()
    weights = reader.read_yaml_safe("weights.yaml")
    assert "composite_weights" in weights

    with pytest.raises(PermissionError):
        reader.read_yaml_safe("../.env.example")
    with pytest.raises(PermissionError):
        reader.read_yaml_safe("/etc/passwd")

    scorer = CompositeSignalScorer()
    now = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
    xau_1w = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "1W", 210, end_utc=now)
    xau_1d = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "1D", 210, end_utc=now)
    xau_4h = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "4H", 120, end_utc=now)
    xau_1h = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "1H", 120, end_utc=now)

    # Evaluate under BLACKOUT_MODE = True with strong positive factors
    sig, diag = scorer.evaluate(
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        bars_1w=xau_1w,
        bars_1d=xau_1d,
        bars_4h=xau_4h,
        bars_exec=xau_1h,
        fundamental_score=0.9,
        orderflow_score=0.9,
        kronos_score=0.8,
        news_score=0.8,
        blackout_active=True,
        blackout_reason="FOMC Rate Decision",
        source_timestamps={"ohlcv": now},
        now_utc=now,
    )
    assert sig.direction == SignalDirection.NEUTRAL

    agent = MultiAgentSynthesizer(api_key="")
    after_agent = await agent.synthesize_and_apply(
        signal=sig,
        diag=TechnicalDiagnostics(
            htf_bias=diag.htf_bias,
            trend_score=diag.trend_score,
            momentum_score=diag.momentum_score,
            atr_14=diag.atr_14,
            supertrend_level=diag.supertrend_level,
            supertrend_direction=diag.supertrend_direction,
            supertrend_flipped=True,
            volatility_spike_2sigma=False,
            squeeze_released=False,
        ),
        macro_context={"real_yield_10y": 1.8, "dxy_broad_index": 121.0, "cftc_gold_percentile_52w": 0.65},
        top_headlines=[],
    )
    # Agent MUST NOT bypass BLACKOUT_MODE!
    assert after_agent.direction == SignalDirection.NEUTRAL
    assert after_agent.agent_synthesis is not None
    assert -10.0 <= after_agent.agent_synthesis.confidence_adjustment <= 10.0

    btc_1d = generate_deterministic_ohlcv(AssetSymbol.BTCUSDT, "1D", 120, end_utc=now)
    port = compute_portfolio_risk_metrics(xau_1d, btc_1d)
    assert abs(sum(port.hrp_weights.values()) - 1.0) < 1e-3
    assert port.portfolio_cvar_95 > 0.0
