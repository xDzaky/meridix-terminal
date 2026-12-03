"""Unit & causal invariance tests for V15 indicators, KnowledgeArchive, and V15 API endpoints."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from src.analytics.knowledge_archive import KnowledgeArchive
from src.quant.indicators_v15 import (
    bollinger_bands_20_2,
    cci_20_signal,
    ema_5_9_crossover,
    evaluate_v15_series,
    news_spike_cooldown_filter,
    rolling_vwap,
)
from src.quant.indicators_v16 import evaluate_v16_series


def test_v15_indicators_strict_causal_invariance() -> None:
    """Modifying future bars must NEVER alter V15 outputs at earlier indices (zero look-ahead)."""
    rng = np.random.default_rng(42)
    n = 120
    closes = 2500.0 + np.cumsum(rng.normal(0.0, 5.0, size=n))
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = np.maximum(opens, closes) + np.abs(rng.normal(2.0, 1.0, size=n))
    lows = np.minimum(opens, closes) - np.abs(rng.normal(2.0, 1.0, size=n))
    volumes = np.abs(rng.normal(1000.0, 200.0, size=n)) + 10.0
    atr_arr = np.full(n, 6.0, dtype=np.float64)

    base = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_arr)

    # Corrupt future bars after index 80 dramatically
    closes_mut = closes.copy()
    highs_mut = highs.copy()
    lows_mut = lows.copy()
    opens_mut = opens.copy()
    closes_mut[81:] += 900.0
    highs_mut[81:] += 950.0
    lows_mut[81:] += 850.0
    opens_mut[81:] += 880.0

    mutated = evaluate_v15_series(opens_mut, highs_mut, lows_mut, closes_mut, volumes, atr_arr)

    for idx in range(81):
        assert base[idx] == mutated[idx], f"Look-ahead leak detected at index {idx}"


def test_v15_news_spike_cooldown_blocks_and_retests() -> None:
    """Large news impulse candle must block entries during cooldown."""
    n = 20
    opens = np.full(n, 100.0)
    highs = np.full(n, 101.0)
    lows = np.full(n, 99.0)
    closes = np.full(n, 100.2)
    atr_arr = np.full(n, 1.5)

    # Inject chaotic bearish news spike at bar 5 (range = 10.0 > 2.4 * 1.5)
    opens[5] = 100.2
    highs[5] = 101.0
    lows[5] = 91.0
    closes[5] = 92.0

    blocked, _ = news_spike_cooldown_filter(opens, highs, lows, closes, atr_arr, cooldown_bars=4)
    assert blocked[5] is True
    assert blocked[6] is True
    assert blocked[9] is True
    assert blocked[10] is False


def test_v15_scalping_primitives_shapes() -> None:
    closes = np.linspace(100.0, 140.0, 60)
    highs = closes + 1.2
    lows = closes - 1.2
    vols = np.full(60, 500.0)

    e5, e9, e_sig = ema_5_9_crossover(closes)
    vw, v_sig = rolling_vwap(highs, lows, closes, vols)
    lo, mid, hi, bb_sig = bollinger_bands_20_2(closes)
    cci, c_sig = cci_20_signal(highs, lows, closes)

    assert len(e5) == len(e9) == len(e_sig) == 60
    assert len(vw) == len(v_sig) == 60
    assert len(lo) == len(mid) == len(hi) == len(bb_sig) == 60
    assert len(cci) == len(c_sig) == 60
    assert e_sig[-1] == "LONG"
    assert c_sig[-1] == "LONG"


def test_knowledge_archive_persists_and_penalizes_sl_patterns(tmp_path: Path) -> None:
    db_file = tmp_path / "test_archive.sqlite3"
    archive = KnowledgeArchive(db_path=db_file)

    archive.archive_news(
        news_id="n1",
        published_utc="2026-11-30T10:00:00+00:00",
        asset="XAU/USD",
        source="Reuters",
        headline="Gold surges after CPI cool-down",
        sentiment_score=0.65,
        impact_level="HIGH",
    )
    archive.archive_analysis(
        analysis_id="a1",
        asset="XAU/USD",
        method_name="V15 HYPER_5X",
        timeframe="1H+4H",
        verdict="NEEDS_CALIBRATION",
        summary="Strong return with elevated drawdown",
        metrics={"net_return_pct": 7185.49},
    )

    base_w = archive.get_pattern_weight("cci_20_momentum")
    for idx in range(4):
        archive.record_trade_lesson(
            lesson_id=f"sl_{idx}",
            asset="BTC/USDT",
            horizon="SHORT_TERM",
            pattern_key="cci_20_momentum",
            direction="LONG",
            outcome="SL",
            pnl_pct=-5.0,
            root_cause="Chased news spike",
            corrective_action="Wait for pullback cool-down",
        )
    penalized_w = archive.get_pattern_weight("cci_20_momentum")
    assert penalized_w < base_w

    summary = archive.get_summary(limit=10)
    assert summary["counts"]["news_count"] == 1
    assert summary["counts"]["analyses_count"] == 1
    assert summary["counts"]["lessons_count"] == 4
    assert summary["counts"]["sl_lessons_count"] == 4
    assert len(summary["knowledge_base"]) >= 12


def test_v16_indicators_strict_causal_invariance() -> None:
    """Modifying future bars must NEVER alter V16 outputs at earlier indices (zero look-ahead)."""
    rng = np.random.default_rng(108)
    n = 150
    closes = 60000.0 + np.cumsum(rng.normal(0.0, 120.0, size=n))
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = np.maximum(opens, closes) + np.abs(rng.normal(60.0, 25.0, size=n))
    lows = np.minimum(opens, closes) - np.abs(rng.normal(60.0, 25.0, size=n))
    volumes = np.abs(rng.normal(500.0, 100.0, size=n)) + 5.0
    atr_arr = np.full(n, 180.0, dtype=np.float64)

    base = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_arr)

    closes_mut = closes.copy()
    highs_mut = highs.copy()
    lows_mut = lows.copy()
    opens_mut = opens.copy()
    closes_mut[121:] += 8000.0
    highs_mut[121:] += 8500.0
    lows_mut[121:] += 7500.0
    opens_mut[121:] += 7900.0

    mutated = evaluate_v16_series(opens_mut, highs_mut, lows_mut, closes_mut, volumes, atr_arr)
    for idx in range(121):
        assert base[idx] == mutated[idx], f"V16 look-ahead leak at index {idx}"
