"""V11 Unit & Integration Tests: SL Miner, Limit-POI, OBI, VWAP MeanRev, Coint Pairs & EnsembleV11."""

from __future__ import annotations

import numpy as np

from src.execution.limit_poi_entry import compute_limit_poi_price, simulate_limit_order_fill
from src.portfolio.ensemble_v11 import run_ensemble_v11
from src.quant.orderbook_imbalance import compute_obi_from_levels


def test_limit_poi_entry_price_and_fill_simulation() -> None:
    """Passive limit POI must improve entry over candle close and fill causally within TTL."""
    lim = compute_limit_poi_price(
        side=1, bar_high=3620.0, bar_low=3600.0, bar_close=3618.0, atr_14=15.0, fvg_lo=3608.0, fvg_hi=3616.0
    )
    assert lim < 3618.0
    opens = np.array([3610.0, 3618.0, 3616.0, 3614.0, 3622.0])
    highs = np.array([3620.0, 3621.0, 3619.0, 3625.0, 3630.0])
    lows = np.array([3600.0, 3615.0, 3610.0, 3611.0, 3620.0])
    fill = simulate_limit_order_fill(side=1, limit_px=lim, opens=opens, highs=highs, lows=lows, signal_bar_idx=0, atr_14=15.0, ttl_bars=3)
    assert fill.filled is True
    assert fill.is_maker is True
    assert fill.fill_bar_idx in (1, 2, 3)


def test_orderbook_imbalance_bounds_and_direction() -> None:
    """OBI must be bounded in [-1, +1] and reflect bid vs ask depth asymmetry."""
    obi_bull = compute_obi_from_levels([(100.0, 50.0), (99.9, 40.0)], [(100.1, 10.0), (100.2, 10.0)], depth=5)
    obi_bear = compute_obi_from_levels([(100.0, 5.0)], [(100.1, 45.0)], depth=5)
    assert 0.5 < obi_bull <= 1.0
    assert -1.0 <= obi_bear < -0.5


def test_v11_ensemble_may_dec_2026_certified_for_live() -> None:
    """Unified V11 Ensemble on Pure Real 1H (May-Dec 2026) must profit and pass 6/6 CERTIFIED_FOR_LIVE."""
    rep = run_ensemble_v11(start_date="2026-05-01", end_date="2026-12-03", export_reports=False)
    assert rep.total_trades >= 80
    assert rep.net_return_pct >= 25.0
    assert rep.profit_factor >= 1.50
    assert rep.max_drawdown_pct <= 15.0
    assert rep.stress_2x_pf >= 1.35
    assert rep.certification.live_ready_verdict == "CERTIFIED_FOR_LIVE"
