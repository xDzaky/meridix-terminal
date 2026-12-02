"""Passive Limit-Order POI Entry Engine (`src/execution/limit_poi_entry.py`).

Implements PRD v11 Section 3 (Engine 1):
Instead of chasing candle-close Market Orders (poor fill + taker fees), places a
Passive Limit Order (TTL = 3 bars) at the optimal institutional retracement:
  - FVG Midpoint (`0.5 * (fvg_lo + fvg_hi)`) if active & within 1.2 * ATR, OR
  - ICT OTE / impulse retracement (`close - 0.32 * bar_range` for Long,
    `close + 0.32 * bar_range` for Short).

Benefits:
- Improves fill price by ~0.30R - 0.50R.
- Captures Maker fee tier (`0.02%` vs `0.04%` Taker on BTC Futures).
- Naturally skips runaway fakeouts that never retest the POI.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class LimitOrderFill:
    filled: bool
    fill_bar_idx: int
    fill_price: float
    limit_price: float
    price_improvement_atr: float
    is_maker: bool = True


def compute_limit_poi_price(
    side: int,
    bar_high: float,
    bar_low: float,
    bar_close: float,
    atr_14: float,
    fvg_lo: float = np.nan,
    fvg_hi: float = np.nan,
    retrace_frac: float = 0.32,
) -> float:
    """Compute strictly causal passive limit order price at FVG midpoint or impulse retracement."""
    bar_rng = max(bar_high - bar_low, 0.25 * atr_14)
    # Default: retrace into the signal bar / impulse (ICT OTE pullback)
    if side == 1:
        ote_px = bar_close - retrace_frac * min(bar_rng, 1.4 * atr_14)
        if not np.isnan(fvg_lo) and not np.isnan(fvg_hi):
            fvg_mid = 0.5 * (fvg_lo + fvg_hi)
            if (bar_close - 1.2 * atr_14) <= fvg_mid < bar_close:
                return float(max(fvg_mid, ote_px))
        return float(ote_px)
    else:
        ote_px = bar_close + retrace_frac * min(bar_rng, 1.4 * atr_14)
        if not np.isnan(fvg_lo) and not np.isnan(fvg_hi):
            fvg_mid = 0.5 * (fvg_lo + fvg_hi)
            if bar_close < fvg_mid <= (bar_close + 1.2 * atr_14):
                return float(min(fvg_mid, ote_px))
        return float(ote_px)


def simulate_limit_order_fill(
    side: int,
    limit_px: float,
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    signal_bar_idx: int,
    atr_14: float,
    ttl_bars: int = 3,
) -> LimitOrderFill:
    """Simulate strictly causal passive limit fill over bars [signal_bar_idx+1 .. +ttl_bars]."""
    n = len(opens)
    ref_market = float(opens[min(signal_bar_idx + 1, n - 1)])
    end_idx = min(n - 1, signal_bar_idx + ttl_bars)
    for k in range(signal_bar_idx + 1, end_idx + 1):
        if side == 1:
            # If bar opens below limit, passive limit fills at open (favorable gap); else if low touches limit
            if opens[k] <= limit_px:
                fill_px = float(opens[k])
                imp = (ref_market - fill_px) / max(atr_14, 1e-8)
                return LimitOrderFill(True, k, fill_px, limit_px, round(imp, 3), True)
            if lows[k] <= limit_px:
                imp = (ref_market - limit_px) / max(atr_14, 1e-8)
                return LimitOrderFill(True, k, float(limit_px), limit_px, round(imp, 3), True)
        else:
            if opens[k] >= limit_px:
                fill_px = float(opens[k])
                imp = (fill_px - ref_market) / max(atr_14, 1e-8)
                return LimitOrderFill(True, k, fill_px, limit_px, round(imp, 3), True)
            if highs[k] >= limit_px:
                imp = (limit_px - ref_market) / max(atr_14, 1e-8)
                return LimitOrderFill(True, k, float(limit_px), limit_px, round(imp, 3), True)

    return LimitOrderFill(False, -1, 0.0, limit_px, 0.0, True)
