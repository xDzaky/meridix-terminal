"""V12 Mentor-Stack Causal Invariance, Large Wall, Cycle Theory & Certified Ensemble Tests."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.core.schemas import AssetSymbol
from src.ingestion.large_orderbook_walls import (
    aggregate_orderbook_walls,
    apply_wall_aware_sl_tp,
    compute_causal_hvn_walls,
)
from src.portfolio.ensemble_v12 import run_ensemble_v12
from src.quant.accumulation_base import detect_accumulation_base_and_sweep
from src.quant.cycle_theory import project_cycle_theory_to_ltf


def _synthetic_1h(n: int = 360, seed: int = 12) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2026-05-01", periods=n, freq="1h", tz="UTC")
    close = 80000.0 * np.exp(np.cumsum(rng.normal(0.0001, 0.006, size=n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.003
    low = np.minimum(open_, close) * 0.997
    vol = rng.uniform(200.0, 2000.0, size=n)
    return pd.DataFrame({"timestamp_utc": ts, "open": open_, "high": high, "low": low, "close": close, "volume": vol})


def test_v12_cycle_walls_and_accumulation_strictly_causal() -> None:
    """Mutating future bars k > cutoff must never alter past Cycle Theory, HVN Walls, or Accumulation Base."""
    df = _synthetic_1h(n=360, seed=12)
    cutoff = 240
    df_mut = df.copy()
    df_mut.loc[cutoff + 1 :, "high"] *= 1.4
    df_mut.loc[cutoff + 1 :, "low"] *= 0.6
    df_mut.loc[cutoff + 1 :, "close"] *= 1.3
    df_mut.loc[cutoff + 1 :, "volume"] *= 8.0

    c1 = project_cycle_theory_to_ltf(df, AssetSymbol.BTCUSDT)
    c2 = project_cycle_theory_to_ltf(df_mut, AssetSymbol.BTCUSDT)
    for k in ("day_of_cycle", "is_failed_cycle", "in_dcl_timing_band"):
        np.testing.assert_array_equal(c1[k][: cutoff + 1], c2[k][: cutoff + 1])

    w1 = compute_causal_hvn_walls(df)
    w2 = compute_causal_hvn_walls(df_mut)
    for k in ("nearest_bid_wall", "nearest_ask_wall", "wall_imbalance"):
        np.testing.assert_allclose(w1[k][: cutoff + 1], w2[k][: cutoff + 1], rtol=0.0, atol=0.0, equal_nan=True)

    a1 = detect_accumulation_base_and_sweep(df, AssetSymbol.BTCUSDT)
    a2 = detect_accumulation_base_and_sweep(df_mut, AssetSymbol.BTCUSDT)
    for k in ("falling_knife_block", "accumulation_sweep_long"):
        np.testing.assert_array_equal(a1[k][: cutoff + 1], a2[k][: cutoff + 1])


def test_large_wall_aggregation_and_front_running_sl_tp() -> None:
    """Wall aggregator must compute WallImb and Wall-Aware TP2 must front-run opposing mega-wall by 0.25%."""
    snap = aggregate_orderbook_walls(
        spot_price=80000.0,
        bids=[(78000.0, 50.0), (77500.0, 30.0)],
        asks=[(82000.0, 10.0), (83000.0, 10.0)],
        sources=["unit_test"],
    )
    assert snap.wall_imbalance > 0.5
    assert snap.nearest_bid_wall is not None and snap.nearest_bid_wall <= 78000.0

    sl_d, tp2, front_ran = apply_wall_aware_sl_tp(
        side=1,
        entry_px=80000.0,
        base_sl_dist=1500.0,
        base_tp2_px=84500.0,
        atr_14=750.0,
        nearest_bid_wall=78500.0,
        nearest_ask_wall=83500.0,
    )
    assert front_ran is True
    assert tp2 == round(83500.0 * 0.9975, 4)
    assert sl_d > 0.0


def test_v12_mentor_stack_ensemble_may_dec_2026_certified() -> None:
    """V12 Mentor-Stack on Pure Real 1H (May-Dec 2026) must beat V11 and pass 6/6 CERTIFIED_FOR_LIVE."""
    rep = run_ensemble_v12(start_date="2026-05-01", end_date="2026-12-03", export_report=False)
    assert rep.net_return_pct >= 40.0
    assert rep.win_or_bep_rate_pct >= 58.0
    assert rep.profit_factor >= 1.60
    assert rep.max_drawdown_pct <= 15.0
    assert rep.stress_2x_pf >= 1.45
    assert rep.certification.live_ready_verdict == "CERTIFIED_FOR_LIVE"
