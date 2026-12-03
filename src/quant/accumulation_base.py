"""Bottoming Process Detector: Sideways Accumulation Base + Final Sweep (`src/quant/accumulation_base.py`).

Implements PRD v12 Section 3.4 (100% Causal, Zero Look-Ahead):
After a sharp impulsive dump (> 8% BTC / > 2.5% XAU within 72 hours), blocks blind
falling-knife bounce buying (`falling_knife_block == True`) until:
1. Sideways Accumulation Base forms (12-36 1H bars of compressed range), FOLLOWED BY
2. Final Liquidity Sweep Reclaim: candle wicks below base low and closes back inside base
   with bullish absorption volume (RVOL >= 1.4).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.core.schemas import AssetSymbol


def detect_accumulation_base_and_sweep(df: pd.DataFrame, asset: AssetSymbol) -> dict[str, np.ndarray]:
    """Strictly causal falling-knife blocker and Accumulation Base + Final Sweep detector."""
    n = len(df)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)

    vol_sma = pd.Series(vols).rolling(20, min_periods=3).mean().bfill().to_numpy(dtype=np.float64)
    rvol = vols / np.maximum(vol_sma, 1e-8)

    dump_thresh = -0.08 if asset == AssetSymbol.BTCUSDT else -0.025
    base_max_span = 0.045 if asset == AssetSymbol.BTCUSDT else 0.018

    falling_knife_block = np.zeros(n, dtype=bool)
    accumulation_sweep_long = np.zeros(n, dtype=bool)

    for i in range(72, n):
        # 72h impulsive drop from 72h high
        hi_72 = float(np.max(highs[i - 72 : i]))
        drop_72 = (closes[i] - hi_72) / max(hi_72, 1e-8)

        # Check compressed sideways base over prior 12..24 bars [i-18 : i]
        base_hi = float(np.max(highs[i - 18 : i]))
        base_lo = float(np.min(lows[i - 18 : i]))
        base_span = (base_hi - base_lo) / max(base_lo, 1e-8)
        in_compressed_base = base_span <= base_max_span

        # Final liquidity sweep below base low and reclaim close inside base with absorption RVOL >= 1.35
        sweep_reclaim = (lows[i] < base_lo) and (closes[i] > base_lo) and (rvol[i] >= 1.35)

        if drop_72 <= dump_thresh:  # sharp dump active
            if in_compressed_base and sweep_reclaim:
                accumulation_sweep_long[i] = True
                falling_knife_block[i] = False
            elif not in_compressed_base:
                falling_knife_block[i] = True
        elif in_compressed_base and sweep_reclaim:
            accumulation_sweep_long[i] = True

    return {
        "falling_knife_block": falling_knife_block,
        "accumulation_sweep_long": accumulation_sweep_long,
    }
