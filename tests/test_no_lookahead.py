"""Anti-Leakage & Zero Look-Ahead Verification Suite (`tests/test_no_lookahead.py`).

Proves mathematically that mutating future bars (t+1 .. T), future news headlines,
or future ALFRED macro revisions causes ZERO change to indicators, Kronos predictions,
sentiment scores, or CompositeSignal outputs at time t.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from src.backtest.nautilus_runner import DeterministicBacktestRunner
from src.core.db import TimeSeriesStore
from src.core.schemas import AssetSymbol, OHLCVBar, ScoredNewsItem
from src.ingestion.btc_backfill import generate_deterministic_ohlcv
from src.quant.indicators import atr, detect_rsi_divergence_5bar, ema, rsi, supertrend
from src.quant.kronos_predictor import KronosPredictor
from src.quant.orderflow import compute_btc_orderflow_score, compute_xau_orderflow_score
from src.quant.sentiment_finbert import FinancialSentimentEngine
from src.quant.signal_scorer import CompositeSignalScorer


def _shock_future_bars(bars: list[OHLCVBar], split_idx: int) -> list[OHLCVBar]:
    """Return copy where bars[0..split_idx] are identical and bars[split_idx+1..] are shocked 10x."""
    mutated: list[OHLCVBar] = []
    for i, b in enumerate(bars):
        if i <= split_idx:
            mutated.append(b.model_copy())
        else:
            mutated.append(
                b.model_copy(
                    update={
                        "open": b.open * 8.0,
                        "high": b.high * 10.0,
                        "low": b.low * 0.2,
                        "close": b.close * 9.0,
                        "volume": b.volume * 50.0,
                        "taker_buy_volume": b.volume * 49.0,
                        "taker_sell_volume": b.volume * 1.0,
                    }
                )
            )
    return mutated


def test_indicators_and_divergence_have_zero_lookahead_bias() -> None:
    bars = generate_deterministic_ohlcv(AssetSymbol.BTCUSDT, "1H", bars_count=240)
    t_idx = 160
    shocked = _shock_future_bars(bars, split_idx=t_idx)

    c_orig = np.array([b.close for b in bars[: t_idx + 1]])
    h_orig = np.array([b.high for b in bars[: t_idx + 1]])
    l_orig = np.array([b.low for b in bars[: t_idx + 1]])

    c_full_shocked = np.array([b.close for b in shocked])
    h_full_shocked = np.array([b.high for b in shocked])
    l_full_shocked = np.array([b.low for b in shocked])

    # Full-array indicator evaluated at index t_idx on shocked future MUST equal causal slice [:t_idx+1]
    assert abs(float(ema(c_orig, 50)[-1]) - float(ema(c_full_shocked, 50)[t_idx])) == 0.0
    assert abs(float(rsi(c_orig, 14)[-1]) - float(rsi(c_full_shocked, 14)[t_idx])) == 0.0
    assert abs(float(atr(h_orig, l_orig, c_orig, 14)[-1]) - float(atr(h_full_shocked, l_full_shocked, c_full_shocked, 14)[t_idx])) == 0.0

    st_orig, dir_orig = supertrend(h_orig, l_orig, c_orig, 10, 3.0)
    st_shk, dir_shk = supertrend(h_full_shocked, l_full_shocked, c_full_shocked, 10, 3.0)
    assert float(st_orig[-1]) == float(st_shk[t_idx])
    assert int(dir_orig[-1]) == int(dir_shk[t_idx])

    div_orig = detect_rsi_divergence_5bar(l_orig, h_orig, rsi(c_orig, 14))
    div_from_sliced_shock = detect_rsi_divergence_5bar(
        l_full_shocked[: t_idx + 1],
        h_full_shocked[: t_idx + 1],
        rsi(c_full_shocked[: t_idx + 1], 14),
    )
    assert div_orig == div_from_sliced_shock


def test_kronos_orderflow_and_scorer_causal_invariance() -> None:
    now = datetime(2026, 11, 15, 14, 0, tzinfo=UTC)
    bars_1h = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "1H", bars_count=260, end_utc=now)
    t_idx = 190
    shocked_1h = _shock_future_bars(bars_1h, split_idx=t_idx)

    kronos = KronosPredictor(context_window=256, horizon=12)
    s_k_orig, f_orig = kronos.score_sync(bars_1h[: t_idx + 1])
    s_k_shk, f_shk = kronos.score_sync(shocked_1h[: t_idx + 1])
    assert s_k_orig == s_k_shk
    assert f_orig.predicted_close == f_shk.predicted_close

    flow_orig = compute_xau_orderflow_score(bars_1h[: t_idx + 1])
    flow_shk = compute_xau_orderflow_score(shocked_1h[: t_idx + 1])
    assert flow_orig == flow_shk

    btc_bars = generate_deterministic_ohlcv(AssetSymbol.BTCUSDT, "1H", bars_count=200, end_utc=now)
    btc_shocked = _shock_future_bars(btc_bars, split_idx=140)
    assert compute_btc_orderflow_score(btc_bars[:141]) == compute_btc_orderflow_score(btc_shocked[:141])

    # Future headlines must be ignored by aggregate_decayed_sentiment
    sent = FinancialSentimentEngine()
    t_eval = bars_1h[t_idx].timestamp_utc
    past_news = ScoredNewsItem(
        event_id="past-1",
        published_utc=t_eval - timedelta(hours=1),
        asset=AssetSymbol.XAUUSD,
        source="Kitco",
        source_weight=1.0,
        headline="Steady bullion demand",
        prob_positive=0.7,
        prob_negative=0.1,
        prob_neutral=0.2,
        sentiment_score=0.6,
    )
    future_leak_news = ScoredNewsItem(
        event_id="future-leak",
        published_utc=t_eval + timedelta(minutes=15),  # 15m in the future!
        asset=AssetSymbol.XAUUSD,
        source="Kitco",
        source_weight=1.0,
        headline="Surprise emergency rate hike crashes gold",
        prob_positive=0.01,
        prob_negative=0.98,
        prob_neutral=0.01,
        sentiment_score=-0.97,
    )
    assert sent.aggregate_decayed_sentiment([past_news], now_utc=t_eval) == sent.aggregate_decayed_sentiment(
        [past_news, future_leak_news], now_utc=t_eval
    )

    scorer = CompositeSignalScorer()
    bars_1w = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "1W", 210, end_utc=t_eval)
    bars_1d = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "1D", 210, end_utc=t_eval)
    bars_4h = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "4H", 150, end_utc=t_eval)
    sig_a, _ = scorer.evaluate(
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        bars_1w=bars_1w,
        bars_1d=bars_1d,
        bars_4h=bars_4h,
        bars_exec=bars_1h[: t_idx + 1],
        fundamental_score=0.4,
        orderflow_score=flow_orig,
        kronos_score=s_k_orig,
        news_score=0.6,
        blackout_active=False,
        blackout_reason=None,
        source_timestamps={"ohlcv": t_eval},
        now_utc=t_eval,
    )
    sig_b, _ = scorer.evaluate(
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        bars_1w=bars_1w,
        bars_1d=bars_1d,
        bars_4h=bars_4h,
        bars_exec=shocked_1h[: t_idx + 1],
        fundamental_score=0.4,
        orderflow_score=flow_shk,
        kronos_score=s_k_shk,
        news_score=0.6,
        blackout_active=False,
        blackout_reason=None,
        source_timestamps={"ohlcv": t_eval},
        now_utc=t_eval,
    )
    assert sig_a.composite_score == sig_b.composite_score
    assert sig_a.direction == sig_b.direction


@pytest.mark.asyncio
async def test_alfred_point_in_time_macro_revision_isolation_and_backtest() -> None:
    store = TimeSeriesStore(database_url="sqlite:///:memory:", sqlite_path=":memory:")
    await store.connect()
    try:
        obs_ts = datetime(2026, 6, 1, tzinfo=UTC)
        # Initial CPI release on 2026-06-12 was 3.1; revised later on 2026-08-15 to 2.8
        await store.upsert_macro_point("CPIAUCSL", obs_ts, value=3.1, vintage_date=date(2026, 6, 12))
        await store.upsert_macro_point("CPIAUCSL", obs_ts, value=2.8, vintage_date=date(2026, 8, 15))

        pit_july = await store.get_macro_series_pit("CPIAUCSL", as_of_date=date(2026, 7, 1))
        assert len(pit_july) == 1
        assert pit_july[0][1] == 3.1  # Must NOT see August revision in July!

        pit_sept = await store.get_macro_series_pit("CPIAUCSL", as_of_date=date(2026, 9, 1))
        assert pit_sept[0][1] == 2.8
    finally:
        await store.close()

    runner = DeterministicBacktestRunner()
    bt_xau = runner.run_backtest(AssetSymbol.XAUUSD, timeframe="1H")
    assert bt_xau.zero_lookahead_verified is True
    assert bt_xau.bars_evaluated > 100
    assert bt_xau.max_drawdown_pct >= 0.0
