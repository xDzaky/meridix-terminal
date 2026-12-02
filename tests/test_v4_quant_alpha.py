"""Unit & Causality Tests for v4 Quant Alpha & 2026 YTD MTF Staged-Profit Engine."""

from __future__ import annotations

import numpy as np

from src.backtest.ytd_mtf_runner import run_ytd_mtf_backtest
from src.core.schemas import AssetSymbol
from src.data_lake.loader_duckdb import get_data_lake
from src.quant.quant_alpha_v4 import (
    causal_hurst_proxy,
    compute_mtf_fundamental_technical_bundle,
    qlib_alpha158_score,
)


def test_quant_alpha_v4_causal_invariance() -> None:
    """Mutating future bars must NEVER change past alpha158, hurst, or composite_v4 scores."""
    lake = get_data_lake()
    df, _ = lake.load_dataframe(AssetSymbol.XAUUSD, "1h", "2026-01-01", "2026-03-15")
    df_base = df.iloc[:300].copy()
    df_mut = df_base.copy()
    # Violently shock the last 40 bars
    df_mut.loc[df_mut.index[-40:], ["open", "high", "low", "close"]] *= 1.45

    b1 = compute_mtf_fundamental_technical_bundle(df_base, AssetSymbol.XAUUSD)
    b2 = compute_mtf_fundamental_technical_bundle(df_mut, AssetSymbol.XAUUSD)

    cutoff = 240
    np.testing.assert_allclose(b1.composite_v4[:cutoff], b2.composite_v4[:cutoff], atol=1e-9)
    np.testing.assert_allclose(b1.hurst[:cutoff], b2.hurst[:cutoff], atol=1e-9)
    np.testing.assert_allclose(b1.alpha158[:cutoff], b2.alpha158[:cutoff], atol=1e-9)
    np.testing.assert_allclose(b1.macro_pit[:cutoff], b2.macro_pit[:cutoff], atol=1e-9)


def test_hurst_and_alpha158_bounds() -> None:
    rng = np.random.default_rng(42)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0.001, 0.01, size=200)))
    opens = np.roll(closes, 1)
    opens[0] = closes[0]
    highs = np.maximum(opens, closes) * 1.005
    lows = np.minimum(opens, closes) * 0.995
    vols = np.full(200, 1000.0)
    atr_arr = np.full(200, 1.5)

    h = causal_hurst_proxy(closes, window=48)
    a158 = qlib_alpha158_score(opens, highs, lows, closes, vols, atr_arr)
    assert np.all((h >= 0.25) & (h <= 0.85))
    assert np.all((a158 >= -1.0) & (a158 <= 1.0))


def test_ytd_2026_mtf_staged_profit_xau_and_btc() -> None:
    res_xau = run_ytd_mtf_backtest(
        AssetSymbol.XAUUSD,
        start_date="2026-01-01",
        end_date="2026-12-02",
        initial_balance_idr=10_000_000.0,
        base_risk_pct=1.5,
        enable_pyramiding=True,
    )
    assert res_xau.total_trades >= 20
    assert res_xau.profit_factor > 1.0
    assert res_xau.final_idr > res_xau.initial_idr
    assert res_xau.max_drawdown_pct < 15.0
    assert res_xau.tp1_count > 0 and res_xau.tp2_count > 0

    res_btc = run_ytd_mtf_backtest(
        AssetSymbol.BTCUSDT,
        start_date="2026-01-01",
        end_date="2026-12-02",
        initial_balance_idr=10_000_000.0,
        base_risk_pct=1.5,
        enable_pyramiding=True,
    )
    assert res_btc.total_trades >= 30
    assert res_btc.profit_factor > 1.2
    # Pure real 1H Binance Vision data (zero 1D->1H interpolation): realistic positive alpha > +20% YTD
    assert res_btc.final_idr > res_btc.initial_idr * 1.20
    assert res_btc.max_drawdown_pct < 18.0
    assert res_btc.tp3_count > 0 and res_btc.runner_exits > 0
