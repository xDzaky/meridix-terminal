"""V13 Multi-Slot ICT Liquidity Hunter Causal Invariance & Jan-Dec 2026 Real 1H Tests."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.quant.ict_patterns_v13 import detect_v13_ict_patterns
from src.strategies.v13_ict_liquidity_hunter import run_v13_jan_dec_2026


def test_v13_ict_patterns_strictly_causal_zero_lookahead() -> None:
    """Mutating future bars k > cutoff must never change past ICT pattern signals."""
    rng = np.random.default_rng(13)
    n = 260
    ts = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    close = 3600.0 * np.exp(np.cumsum(rng.normal(0.0002, 0.004, size=n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.003
    low = np.minimum(open_, close) * 0.997
    vol = rng.uniform(300.0, 2000.0, size=n)
    df = pd.DataFrame({"timestamp_utc": ts, "open": open_, "high": high, "low": low, "close": close, "volume": vol})

    cutoff = 180
    df_mut = df.copy()
    df_mut.loc[cutoff + 1 :, "high"] *= 1.4
    df_mut.loc[cutoff + 1 :, "low"] *= 0.6
    df_mut.loc[cutoff + 1 :, "close"] *= 1.25
    df_mut.loc[cutoff + 1 :, "volume"] *= 6.0

    p1 = detect_v13_ict_patterns(df)
    p2 = detect_v13_ict_patterns(df_mut)
    for key in ("fib_ote_sig", "liq_fakeout_ob", "consol_sweep_ob", "breaker_rev_sig", "ict_hunt_sig"):
        np.testing.assert_array_equal(p1[key][: cutoff + 1], p2[key][: cutoff + 1])


def test_v13_ict_hunter_jan_dec_2026_high_win_rate_and_profit() -> None:
    """V13 Multi-Slot ICT Liquidity Hunter must achieve >=70% Win/BEP and positive profit on Jan-Dec 2026 real 1H."""
    rep = run_v13_jan_dec_2026(start_date="2026-01-01", end_date="2026-12-03", risk_mode="SAFE_CERTIFIED", export_report=False)
    assert rep.total_trades >= 200
    assert rep.win_or_bep_rate_pct >= 70.0
    assert rep.full_sl_rate_pct <= 30.0
    assert rep.net_return_pct >= 15.0
    assert rep.profit_factor >= 1.20
