"""V10 Real-Backtest Provenance Audit, Regime Causal Invariance & BTC Oct-Dec Fix Tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from src.backtest.v10_alpha_runner import (
    export_btc_oct_dec_sl_autopsy,
    run_v10_may_dec_2026_suite,
)
from src.quant.regime_v10 import (
    DirectionalStreakBrake,
    compute_regime_v10_arrays,
    quarter_kelly_risk_pct,
)


def test_regime_v10_strictly_causal_zero_lookahead() -> None:
    """Mutating future bars k > cutoff must never change CHOP_14, KER_20, Weekly VWAP, or ATR spike."""
    rng = np.random.default_rng(11)
    n = 240
    ts = pd.date_range("2026-05-01", periods=n, freq="1h", tz="UTC")
    close = 3500.0 * np.exp(np.cumsum(rng.normal(0.0002, 0.003, size=n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.002
    low = np.minimum(open_, close) * 0.998
    vol = rng.uniform(500.0, 2000.0, size=n)
    df = pd.DataFrame({"timestamp_utc": ts, "open": open_, "high": high, "low": low, "close": close, "volume": vol})

    cutoff = 160
    df_mut = df.copy()
    df_mut.loc[cutoff + 1 :, "high"] *= 1.4
    df_mut.loc[cutoff + 1 :, "low"] *= 0.6
    df_mut.loc[cutoff + 1 :, "close"] *= 1.3
    df_mut.loc[cutoff + 1 :, "volume"] *= 6.0

    r1 = compute_regime_v10_arrays(df)
    r2 = compute_regime_v10_arrays(df_mut)
    for key in ("chop_14", "ker_20", "weekly_vwap", "atr_spike_ratio", "regime_code"):
        np.testing.assert_allclose(r1[key][: cutoff + 1], r2[key][: cutoff + 1], rtol=0.0, atol=0.0, equal_nan=True)


def test_directional_streak_brake_and_quarter_kelly_bounds() -> None:
    """2 consecutive Full SLs within 48h must freeze that side for 48h unless lifted by fresh 4H BOS."""
    brake = DirectionalStreakBrake(freeze_hours=48)
    t0 = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)
    brake.record_trade_outcome(side=1, is_full_sl=True, ts=t0)
    assert brake.is_blocked(1, t0 + timedelta(hours=1)) is False
    brake.record_trade_outcome(side=1, is_full_sl=True, ts=t0 + timedelta(hours=6))
    assert brake.is_blocked(1, t0 + timedelta(hours=10)) is True
    assert brake.is_blocked(-1, t0 + timedelta(hours=10)) is False
    assert brake.is_blocked(1, t0 + timedelta(hours=60)) is False

    # Quarter-Kelly bounds & DD>5% throttle
    assert 0.5 <= quarter_kelly_risk_pct(0.60, 2.0, min_risk_pct=0.5, max_risk_pct=2.0, current_drawdown_pct=0.0) <= 2.0
    assert quarter_kelly_risk_pct(0.75, 2.5, min_risk_pct=0.5, max_risk_pct=2.0, current_drawdown_pct=6.0) <= 0.75


def test_v10_may_dec_2026_pure_real_1h_provenance_and_profitability(tmp_path: Path) -> None:
    """Both XAU/USD and BTC/USDT must pass pure real 1H provenance (0 cliffs, friction>0) and profit in May-Dec 2026."""
    res = run_v10_may_dec_2026_suite()

    xau_c = res["XAU/USD"]["conservative"]
    btc_a = res["BTC/USDT"]["aggressive"]

    assert xau_c.provenance.pure_real_1h is True
    assert xau_c.provenance.outlier_cliff_bars == 0
    assert xau_c.provenance.total_friction_idr > 0
    assert xau_c.net_return_pct > 5.0
    assert xau_c.profit_factor >= 1.5

    assert btc_a.provenance.pure_real_1h is True
    assert btc_a.provenance.outlier_cliff_bars == 0
    assert btc_a.provenance.total_friction_idr > 0
    assert btc_a.net_return_pct > 10.0
    assert btc_a.profit_factor >= 1.5
    assert btc_a.sl_blocked_chop > 500

    # Verify Oct-Dec BTC SL Autopsy JSON export & positive turnaround vs V9
    out_json = tmp_path / "btc_oct_dec_sl_autopsy.json"
    aut = export_btc_oct_dec_sl_autopsy(output_path=out_json)
    assert out_json.exists()
    assert aut["net_return_pct"] > 0.0
    assert aut["provenance"]["pure_real_1h"] is True
