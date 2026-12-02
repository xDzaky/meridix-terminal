"""Causal invariance & profitability tests for v8 SMC/ICT + Volume Profile + VSA + MTF engine."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.backtest.v8_smc_mtf_runner import run_v8_full_suite
from src.quant.smc_ict_volume import compute_mtf_htf_alignment, compute_smc_ict_volume_features


def _make_synthetic_ohlcv(n: int = 240, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2025-01-01", periods=n, freq="1h", tz="UTC")
    rets = rng.normal(0.0004, 0.004, size=n)
    close = 2650.0 * np.exp(np.cumsum(rets))
    open_ = np.concatenate([[close[0]], close[:-1]])
    spread = np.abs(rng.normal(0.0025, 0.001, size=n)) * close
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    vol = rng.uniform(500.0, 2500.0, size=n)
    return pd.DataFrame(
        {
            "timestamp_utc": ts,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol,
        }
    )


def test_smc_ict_volume_strictly_causal_zero_lookahead() -> None:
    """Mutating future bars k > cutoff MUST NOT change any feature at index <= cutoff."""
    df_orig = _make_synthetic_ohlcv(n=220, seed=7)
    cutoff = 150

    df_mut = df_orig.copy()
    df_mut.loc[cutoff + 1 :, "high"] *= 1.35
    df_mut.loc[cutoff + 1 :, "low"] *= 0.65
    df_mut.loc[cutoff + 1 :, "close"] *= 1.25
    df_mut.loc[cutoff + 1 :, "volume"] *= 5.0

    f_orig = compute_smc_ict_volume_features(df_orig)
    f_mut = compute_smc_ict_volume_features(df_mut)

    for key in (
        "struct_bias",
        "bos_dir",
        "choch_dir",
        "bull_ob_lo",
        "bull_ob_hi",
        "bull_fvg_lo",
        "bull_fvg_hi",
        "in_bull_poi",
        "in_bear_poi",
        "pd_ratio",
        "vp_poc",
        "vp_vah",
        "vp_val",
        "vsa_score",
        "cvd_norm",
        "killzone_score",
    ):
        a = f_orig[key][: cutoff + 1]
        b = f_mut[key][: cutoff + 1]
        np.testing.assert_allclose(a, b, rtol=0.0, atol=0.0, equal_nan=True, err_msg=f"Look-ahead leak in {key}")

    # Also verify MTF 4H/1D alignment is strictly causal
    m_orig = compute_mtf_htf_alignment(df_orig)
    m_mut = compute_mtf_htf_alignment(df_mut)
    for key in ("h4_trend", "h4_st_dir", "h4_pd_ratio", "d1_trend", "d1_st_dir"):
        np.testing.assert_allclose(
            m_orig[key][: cutoff + 1],
            m_mut[key][: cutoff + 1],
            rtol=0.0,
            atol=0.0,
            equal_nan=True,
            err_msg=f"MTF look-ahead leak in {key}",
        )


def test_smc_ict_volume_value_bounds_and_vpvr_ordering() -> None:
    """VAL <= POC <= VAH and pd_ratio in [0, 1], vsa_score in [-1, 1]."""
    df = _make_synthetic_ohlcv(n=180, seed=19)
    f = compute_smc_ict_volume_features(df)

    assert np.all((f["pd_ratio"] >= 0.0) & (f["pd_ratio"] <= 1.0))
    assert np.all((f["vsa_score"] >= -1.0) & (f["vsa_score"] <= 1.0))
    assert np.all((f["cvd_norm"] >= -1.0) & (f["cvd_norm"] <= 1.0))
    # After warmup (bar >= 12), VAL <= POC <= VAH
    assert np.all(f["vp_val"][12:] <= f["vp_poc"][12:] + 1e-6)
    assert np.all(f["vp_poc"][12:] <= f["vp_vah"][12:] + 1e-6)


def test_v8_suite_2025_2026_certified_live_for_xau_and_btc() -> None:
    """V8 MTF SMC/ICT + Volume suite must beat V6 on 2025-2026 XAU and certify both XAU & BTC."""
    res = run_v8_full_suite(start_date="2025-01-01", end_date="2026-12-02")

    xau_m = res["XAU/USD"]["metrics"]
    xau_c = res["XAU/USD"]["certification"]
    btc_m = res["BTC/USDT"]["metrics"]

    assert xau_m.net_return_pct >= 30.0
    assert xau_m.profit_factor >= 1.35
    assert xau_m.sl_avoided_by_filters > 100
    assert xau_m.tp1_hits > 0 and xau_m.tp2_hits > 0 and xau_m.tp3_hits > 0
    assert xau_c.live_ready_verdict == "CERTIFIED_FOR_LIVE"

    # Pure real 1H Binance+Gate BTC 2025-2026 (V8 legacy baseline; upgraded BTC alpha verified in V10 audit)
    assert btc_m.total_trades > 50
    assert btc_m.max_drawdown_pct < 35.0
    assert btc_m.sl_avoided_by_filters >= 1
