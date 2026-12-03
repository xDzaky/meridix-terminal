"""V14 Multi-Horizon Causal Invariance & Jan-Nov 2026 Real 1H/4H Tests."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.portfolio.v14_multi_horizon import run_v14_jan_nov_2026
from src.quant.indicators_v14 import compute_v14_indicator_signals


def test_v14_indicators_strictly_causal_zero_lookahead() -> None:
    """Mutating future bars k > cutoff must never alter past MFI, SuperTrend+EMA20, RSI, or MMXM IFVG."""
    rng = np.random.default_rng(14)
    n = 240
    ts = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    close = 82000.0 * np.exp(np.cumsum(rng.normal(0.0001, 0.005, size=n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.003
    low = np.minimum(open_, close) * 0.997
    vol = rng.uniform(500.0, 2500.0, size=n)
    df = pd.DataFrame({"timestamp_utc": ts, "open": open_, "high": high, "low": low, "close": close, "volume": vol})

    cutoff = 160
    df_mut = df.copy()
    df_mut.loc[cutoff + 1 :, "high"] *= 1.4
    df_mut.loc[cutoff + 1 :, "low"] *= 0.6
    df_mut.loc[cutoff + 1 :, "close"] *= 1.3
    df_mut.loc[cutoff + 1 :, "volume"] *= 7.0

    s1 = compute_v14_indicator_signals(df)
    s2 = compute_v14_indicator_signals(df_mut)
    for k in ("mfi_14", "ema_20", "st_dir", "mfi_ema_sig", "st_ema_sig", "rsi_mom_sig", "mmxm_ifvg_sig"):
        np.testing.assert_allclose(s1[k][: cutoff + 1], s2[k][: cutoff + 1], rtol=0.0, atol=0.0, equal_nan=True)


def test_v14_multi_horizon_jan_nov_2026_doubles_capital_on_real_data() -> None:
    """V14 Multi-Horizon (Short-Term + High-Stake Long-Term) must exceed +100% on Jan-Nov 2026 pure real data."""
    rep = run_v14_jan_nov_2026(start_date="2026-01-01", end_date="2026-11-30", profile="SAFE_CERTIFIED", export_report=False)
    assert rep.short_term_trades >= 200
    assert rep.long_term_trades >= 50
    assert rep.net_return_pct >= 100.0
    assert rep.profit_factor >= 1.40
    assert rep.stress_2x_pf >= 1.30
