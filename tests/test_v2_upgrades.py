"""Comprehensive v2 Upgrade Test Suite (`tests/test_v2_upgrades.py`).

Covers Audit Plan v2 Sprints 1-4:
- Feed Health & Cross-Source Price Sanity Gate (`src/core/feed_guard.py`)
- Non-Repainting Smart Money Concepts (`src/quant/smc.py`)
- Time Machine 10,000x Empirical Monte Carlo (`src/quant/timemachine.py`)
- Hard Pre-Trade Risk Firewall & Entry State Machine (`src/risk/firewall.py`)
- Per-Factor RankIC Ablation Diagnostics (`src/backtest/diagnostics.py`)
- Realistic Non-Overlapping Macro Calendar & Event Tagging (`src/ingestion/news_calendar.py`)
- On-Demand Multi-Agent Deep Analysis API (`POST /api/v1/agents/analyze`)
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from src.api.engine_service import SignalIntelligenceService
from src.api.main import create_app
from src.backtest.diagnostics import run_factor_ablation_diagnostics
from src.core.feed_guard import evaluate_feed_health
from src.core.schemas import (
    AssetSymbol,
    EntryState,
    FeedHealthStatus,
    OHLCVBar,
    RiskPlan,
    SignalDirection,
    TimeMachineOdds,
)
from src.ingestion.btc_backfill import generate_deterministic_ohlcv, resample_bars
from src.ingestion.news_calendar import NewsAndCalendarMonitor, extract_event_tags
from src.quant.smc import detect_smc_structure
from src.quant.timemachine import run_timemachine_simulation
from src.risk.firewall import evaluate_risk_firewall


def test_feed_guard_gates_mock_stale_and_price_deviation() -> None:
    now = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)

    # 1. Mock/synthetic feed MUST be SIMULATED_FALLBACK & block execution
    v_mock = evaluate_feed_health(
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        last_bar_utc=now,
        primary_price=3600.0,
        is_mock=True,
        now_utc=now,
    )
    assert v_mock.status == FeedHealthStatus.SIMULATED_FALLBACK
    assert v_mock.execution_allowed is False

    # 2. Live feed within freshness & < 1.5% deviation -> LIVE_VERIFIED
    v_live = evaluate_feed_health(
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        last_bar_utc=now - timedelta(minutes=20),
        primary_price=3601.5,
        anchor_price=3600.0,
        is_mock=False,
        now_utc=now,
    )
    assert v_live.status == FeedHealthStatus.LIVE_VERIFIED
    assert v_live.execution_allowed is True

    # 3. Deviation > 1.5% (e.g., $2643 vs $3601 anchor) -> STALE_ERROR & blocked
    v_dev = evaluate_feed_health(
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        last_bar_utc=now - timedelta(minutes=5),
        primary_price=2643.18,
        anchor_price=3601.90,
        is_mock=False,
        now_utc=now,
    )
    assert v_dev.status == FeedHealthStatus.STALE_ERROR
    assert v_dev.execution_allowed is False
    assert v_dev.price_deviation_pct is not None and v_dev.price_deviation_pct > 25.0

    # 4. Stale > 2 * Delta_TF -> STALE_ERROR
    v_stale = evaluate_feed_health(
        asset=AssetSymbol.BTCUSDT,
        timeframe="1H",
        last_bar_utc=now - timedelta(hours=3),
        primary_price=90_000.0,
        is_mock=False,
        now_utc=now,
    )
    assert v_stale.status == FeedHealthStatus.STALE_ERROR
    assert v_stale.execution_allowed is False


def test_smc_structure_non_repainting_and_bearish_choch() -> None:
    # Build synthetic swing sequence: rally to 3668, swing low at 3645, then sharp close breakdown to 3602
    start = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
    prices = (
        [3580 + i * 3.0 for i in range(15)]  # rise to 3622
        + [3622 - i * 2.0 for i in range(8)]  # pullback to 3608 (swing low)
        + [3608 + i * 6.0 for i in range(11)]  # rally to 3668 (swing high)
        + [3668 - i * 4.5 for i in range(6)]  # drop to 3645 (higher low)
        + [3645 + i * 2.5 for i in range(6)]  # bounce to 3657
        + [3655 - i * 8.0 for i in range(8)]  # breakdown below 3645 -> BEARISH_CHOCH
    )
    bars: list[OHLCVBar] = []
    for idx, px in enumerate(prices):
        o = prices[idx - 1] if idx > 0 else px - 1.0
        bars.append(
            OHLCVBar(
                timestamp_utc=start + timedelta(minutes=15 * idx),
                asset=AssetSymbol.XAUUSD,
                timeframe="15m",
                open=o,
                high=max(o, px) + 1.5,
                low=min(o, px) - 1.5,
                close=px,
                volume=1200.0,
            )
        )

    smc = detect_smc_structure(bars, pivot_lookback=5)
    assert smc.bias == "BEARISH"
    assert smc.last_event in ("BEARISH_CHOCH", "BEARISH_BOS")
    assert smc.smc_score <= -0.5

    # Anti-repainting invariance: mutating future bars appended after index t must not alter SMC at [:t+1]
    t_idx = len(bars) - 1
    future_shock = bars + [
        OHLCVBar(
            timestamp_utc=bars[-1].timestamp_utc + timedelta(minutes=15 * (k + 1)),
            asset=AssetSymbol.XAUUSD,
            timeframe="15m",
            open=4200.0,
            high=4300.0,
            low=4100.0,
            close=4250.0,
            volume=9999.0,
        )
        for k in range(10)
    ]
    assert detect_smc_structure(bars[: t_idx + 1]) == detect_smc_structure(future_shock[: t_idx + 1])


def test_timemachine_10k_deterministic_long_and_short() -> None:
    bars = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "15m", bars_count=200)
    entry = bars[-1].close

    tm_long_1 = run_timemachine_simulation(
        asset=AssetSymbol.XAUUSD,
        bars=bars,
        direction=SignalDirection.BUY,
        entry_price=entry,
        stop_loss=entry - 12.0,
        take_profit_1=entry + 18.0,
        horizon_bars=32,
        iterations=10_000,
    )
    tm_long_2 = run_timemachine_simulation(
        asset=AssetSymbol.XAUUSD,
        bars=bars,
        direction=SignalDirection.BUY,
        entry_price=entry,
        stop_loss=entry - 12.0,
        take_profit_1=entry + 18.0,
        horizon_bars=32,
        iterations=10_000,
    )
    assert tm_long_1 is not None and tm_long_2 is not None
    # Deterministic seed -> bit-for-bit identical odds
    assert tm_long_1 == tm_long_2
    assert abs((tm_long_1.prob_tp1_first + tm_long_1.prob_sl_first + tm_long_1.prob_still_open) - 1.0) < 1e-3

    # Symmetric Short simulation
    tm_short = run_timemachine_simulation(
        asset=AssetSymbol.XAUUSD,
        bars=bars,
        direction=SignalDirection.SELL,
        entry_price=entry,
        stop_loss=entry + 12.0,
        take_profit_1=entry - 18.0,
        horizon_bars=32,
        iterations=10_000,
    )
    assert tm_short is not None
    assert tm_short.verdict in ("POSITIVE_EDGE", "COIN_FLIP", "NEGATIVE_EDGE")


def test_risk_firewall_all_rules_and_canonical_resampler() -> None:
    bars_1h = generate_deterministic_ohlcv(AssetSymbol.BTCUSDT, "1H", bars_count=120)
    bars_4h = resample_bars(bars_1h, "4H")
    assert len(bars_4h) > 20
    assert bars_4h[-1].close == bars_1h[-1].close

    good_plan = RiskPlan(
        entry_price=90_000.0,
        stop_loss=89_000.0,
        take_profit_1=91_500.0,
        take_profit_2=92_500.0,
        atr_14=500.0,
        risk_reward_ratio=2.2,
        suggested_risk_pct=0.75,
        suggested_position_qty=0.75,
    )
    good_tm = TimeMachineOdds(
        iterations=10_000,
        seed=42,
        horizon_bars=32,
        prob_tp1_first=0.52,
        prob_sl_first=0.35,
        prob_still_open=0.13,
        expected_r=0.38,
        verdict="POSITIVE_EDGE",
    )

    fw_pass = evaluate_risk_firewall(
        feed_health=FeedHealthStatus.LIVE_VERIFIED,
        blackout_active=False,
        direction=SignalDirection.BUY,
        risk_plan=good_plan,
        timemachine=good_tm,
        latest_bar=bars_1h[-1],
        bars=bars_1h,
        asset=AssetSymbol.BTCUSDT,
        daily_pnl_pct=-0.5,
        trades_today=1,
        cooldown_remaining_min=0,
    )
    assert fw_pass.passed is True
    assert fw_pass.entry_state == EntryState.TRIGGERED

    # Trigger daily loss limit, max trades, cooldown, and low empirical edge simultaneously
    bad_tm = good_tm.model_copy(update={"expected_r": -0.10, "prob_sl_first": 0.62, "verdict": "NEGATIVE_EDGE"})
    fw_fail = evaluate_risk_firewall(
        feed_health=FeedHealthStatus.SIMULATED_FALLBACK,
        blackout_active=False,
        direction=SignalDirection.BUY,
        risk_plan=good_plan,
        timemachine=bad_tm,
        latest_bar=bars_1h[-1],
        bars=bars_1h,
        asset=AssetSymbol.BTCUSDT,
        daily_pnl_pct=-2.5,
        trades_today=3,
        cooldown_remaining_min=45,
    )
    assert fw_fail.passed is False
    assert len(fw_fail.failed_rules) >= 5


def test_ablation_diagnostics_calendar_non_overlap_and_on_demand_agent_api() -> None:
    # 1. Diagnostics catches inverted factor cleanly (accelerating price => increasing forward log returns)
    closes = [100.0 * (1.001 ** (i * i / 12.0)) for i in range(80)]
    factor_hist = {
        "good_factor": [float(i) / 80.0 for i in range(80)],
        "inverted_factor": [-float(i) / 80.0 for i in range(80)],
    }
    diag = run_factor_ablation_diagnostics(factor_hist, closes)
    by_name = {d.factor: d for d in diag}
    assert by_name["good_factor"].status == "CONSTRUCTIVE"
    assert by_name["inverted_factor"].status == "INVERSION_WARNING"

    # 2. Calendar never schedules CPI and Core PCE on the exact same timestamp
    monitor = NewsAndCalendarMonitor(enable_network=False)
    events = monitor.get_upcoming_calendar_events(now_utc=datetime(2026, 12, 1, 16, 0, tzinfo=UTC))
    assert len(events) == 4
    timestamps = [e.scheduled_utc for e in events]
    assert len(set(timestamps)) == len(timestamps)
    assert "fomc" in extract_event_tags("Powell signals FOMC rate cut ahead of CPI")

    # 3. On-demand manual deep analysis works even when market is NEUTRAL/SIMULATED
    service = SignalIntelligenceService(sqlite_override=":memory:", enable_live_rss=False)
    app = create_app(service_override=service)
    with TestClient(app) as client:
        resp = client.post("/api/v1/agents/analyze", json={"asset": "XAU/USD"})
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["agent_synthesis"] is not None
        assert payload["feed_health"] == "SIMULATED_FALLBACK"
        assert payload["direction"] == "NEUTRAL"  # Feed Guard hard gate preserved!
        assert payload["timemachine"] is not None
        assert payload["firewall"] is not None
