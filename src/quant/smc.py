"""Deterministic Non-Repainting Smart Money Concepts (SMC) Engine (`src/quant/smc.py`).

Implements Audit Plan v2 Section 4.2:
- Confirmed Swing High/Low pivots with lookback L=5 bars left & right (confirmed strictly at i+L <= t, zero look-ahead).
- BOS (Break of Structure) & CHoCH (Change of Character) on candle close.
- Equal Highs / Equal Lows (EQH / EQL) liquidity pools within 0.15 * ATR(14).
- Weak High / Strong Low structural levels and nearest Bullish/Bearish Order Block zone.
- SMC Structure Score S_smc in [-1.0, +1.0].
"""

from __future__ import annotations

import numpy as np

from src.core.schemas import OHLCVBar, SMCStructure
from src.quant.indicators import atr


def detect_smc_structure(bars: list[OHLCVBar], pivot_lookback: int = 5) -> SMCStructure:
    """Detect non-repainting market structure (BOS, CHoCH, EQH/EQL, Order Blocks)."""
    n = len(bars)
    if n < 2 * pivot_lookback + 6:
        return SMCStructure(bias="RANGING", smc_score=0.0)

    o = np.array([b.open for b in bars], dtype=np.float64)
    h = np.array([b.high for b in bars], dtype=np.float64)
    lo = np.array([b.low for b in bars], dtype=np.float64)
    c = np.array([b.close for b in bars], dtype=np.float64)

    atr_arr = atr(h, lo, c, period=14)
    cur_atr = (
        float(atr_arr[-1])
        if not np.isnan(atr_arr[-1]) and atr_arr[-1] > 0.0
        else max(float(c[-1]) * 0.002, 1e-6)
    )
    eq_tol = 0.15 * cur_atr

    # Strictly causal swing pivots: index `i` is only confirmed once `i + L <= n - 1`
    swing_highs: list[tuple[int, float]] = []
    swing_lows: list[tuple[int, float]] = []

    for i in range(pivot_lookback, n - pivot_lookback):
        win_h = h[i - pivot_lookback : i + pivot_lookback + 1]
        win_l = lo[i - pivot_lookback : i + pivot_lookback + 1]
        if h[i] == np.max(win_h) and h[i] > h[i - 1]:
            swing_highs.append((i, float(h[i])))
        if lo[i] == np.min(win_l) and lo[i] < lo[i - 1]:
            swing_lows.append((i, float(lo[i])))

    if not swing_highs or not swing_lows:
        return SMCStructure(bias="RANGING", smc_score=0.0)

    # Equal Highs (EQH) & Equal Lows (EQL) liquidity pools
    eqh_levels: list[float] = []
    for k in range(1, len(swing_highs)):
        if abs(swing_highs[k][1] - swing_highs[k - 1][1]) <= eq_tol:
            eqh_levels.append(round(0.5 * (swing_highs[k][1] + swing_highs[k - 1][1]), 2))

    eql_levels: list[float] = []
    for k in range(1, len(swing_lows)):
        if abs(swing_lows[k][1] - swing_lows[k - 1][1]) <= eq_tol:
            eql_levels.append(round(0.5 * (swing_lows[k][1] + swing_lows[k - 1][1]), 2))

    # Chronological BOS / CHoCH state machine across bars using only previously confirmed pivots
    bias = "RANGING"
    last_event: str | None = None
    last_event_bar = -1
    last_sh_px: float | None = None
    last_sl_px: float | None = None
    last_sh_idx = -1
    last_sl_idx = -1
    broken_sh_idx = -1
    broken_sl_idx = -1

    sh_ptr = 0
    sl_ptr = 0

    for t in range(2 * pivot_lookback, n):
        # Advance pivots whose confirmation bar (idx + L) <= t
        while sh_ptr < len(swing_highs) and swing_highs[sh_ptr][0] + pivot_lookback <= t:
            last_sh_idx, last_sh_px = swing_highs[sh_ptr]
            sh_ptr += 1
        while sl_ptr < len(swing_lows) and swing_lows[sl_ptr][0] + pivot_lookback <= t:
            last_sl_idx, last_sl_px = swing_lows[sl_ptr]
            sl_ptr += 1

        close_t = float(c[t])
        if last_sh_px is not None and last_sh_idx != broken_sh_idx and close_t > last_sh_px:
            last_event = "BULLISH_CHOCH" if bias == "BEARISH" else "BULLISH_BOS"
            bias = "BULLISH"
            last_event_bar = t
            broken_sh_idx = last_sh_idx
        elif last_sl_px is not None and last_sl_idx != broken_sl_idx and close_t < last_sl_px:
            last_event = "BEARISH_CHOCH" if bias == "BULLISH" else "BEARISH_BOS"
            bias = "BEARISH"
            last_event_bar = t
            broken_sl_idx = last_sl_idx

    # Identify nearest Order Block: last opposing candle immediately preceding the structural break
    nearest_ob: tuple[float, float] | None = None
    if last_event_bar > 3:
        search_start = max(0, last_event_bar - 12)
        if bias == "BULLISH":
            for k in range(last_event_bar - 1, search_start - 1, -1):
                if c[k] < o[k]:  # last bearish candle before bullish displacement
                    nearest_ob = (round(float(lo[k]), 2), round(float(h[k]), 2))
                    break
        elif bias == "BEARISH":
            for k in range(last_event_bar - 1, search_start - 1, -1):
                if c[k] > o[k]:  # last bullish candle before bearish displacement
                    nearest_ob = (round(float(lo[k]), 2), round(float(h[k]), 2))
                    break

    cur_close = float(c[-1])
    in_ob = bool(
        nearest_ob is not None
        and (nearest_ob[0] - 0.25 * cur_atr) <= cur_close <= (nearest_ob[1] + 0.25 * cur_atr)
    )

    smc_score = 0.0
    if last_event == "BULLISH_BOS":
        smc_score = 1.0 if in_ob else 0.70
    elif last_event == "BULLISH_CHOCH":
        smc_score = 0.50
    elif last_event == "BEARISH_CHOCH":
        smc_score = -0.50
    elif last_event == "BEARISH_BOS":
        smc_score = -1.0 if in_ob else -0.70

    weak_high = round(last_sh_px, 2) if last_sh_px is not None else None
    strong_low = round(last_sl_px, 2) if last_sl_px is not None else None

    return SMCStructure(
        bias=bias,
        last_event=last_event,
        weak_high=weak_high,
        strong_low=strong_low,
        nearest_ob_zone=nearest_ob,
        eqh_levels=eqh_levels[-3:],
        eql_levels=eql_levels[-3:],
        smc_score=round(float(np.clip(smc_score, -1.0, 1.0)), 4),
    )
