"""V18 Causal Market Structure & Institutional SMC Entry Indicators.

Implements the four newly provided playbooks with strict zero look-ahead bias
(every output at index `i` depends strictly on `bars[:i+1]`):
1. 4-Step Range Zone Breakout & Retest (`range_breakout_retest`).
2. Spartan Market Structure: LL -> LH retesting prior Low (SELL) / HH -> HL retesting prior High (BUY).
3. Sniper Rising/Falling Wedge Compression into Supply/Demand Zone (`wedge_compression_supply_demand`).
4. ICT/SMC Liquidity Grab (X) + Internal BOS + IFC + Inducement Sniper Entry (`inducement_lq_grab_ifc_entry`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

Direction = Literal["LONG", "SHORT", "NEUTRAL"]


@dataclass(frozen=True)
class V18SignalSnapshot:
    range_break_retest: Direction
    structure_lh_hl_retest: Direction
    wedge_supply_demand: Direction
    inducement_ifc_entry: Direction
    v18_score: float


def range_breakout_retest(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    lookback: int = 24,
) -> list[Direction]:
    """4-Step Zone Breakout + Retest Rejection (Image 0)."""
    n = len(closes)
    out: list[Direction] = ["NEUTRAL"] * n
    for i in range(lookback + 4, n):
        cur_atr = max(float(atr[i]), 1e-9)
        box_hi = float(np.max(highs[i - lookback : i - 4]))
        box_lo = float(np.min(lows[i - lookback : i - 4]))
        if box_hi - box_lo < 1.2 * cur_atr:
            continue

        # Bearish breakout below range low + pullback retest + rejection close
        if float(np.min(closes[i - 4 : i])) < box_lo - 0.2 * cur_atr:
            if abs(float(highs[i]) - box_lo) <= 0.50 * cur_atr and closes[i] < opens[i] and closes[i] < box_lo:
                out[i] = "SHORT"
                continue

        # Bullish breakout above range high + pullback retest + rejection close
        if float(np.max(closes[i - 4 : i])) > box_hi + 0.2 * cur_atr:
            if abs(float(lows[i]) - box_hi) <= 0.50 * cur_atr and closes[i] > opens[i] and closes[i] > box_hi:
                out[i] = "LONG"
    return out


def market_structure_lh_hl_retest(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    lookback: int = 28,
) -> list[Direction]:
    """Spartan Market Structure: LL -> LH retesting previous low (SELL) / HH -> HL retesting previous high (BUY)."""
    n = len(closes)
    out: list[Direction] = ["NEUTRAL"] * n
    half = lookback // 2
    for i in range(lookback + 3, n):
        cur_atr = max(float(atr[i]), 1e-9)
        prev_low = float(np.min(lows[i - lookback : i - half]))
        recent_low = float(np.min(lows[i - half : i]))
        prev_high = float(np.max(highs[i - lookback : i - half]))
        recent_high = float(np.max(highs[i - half : i]))

        # Downtrend continuation: made LL below prev_low, now forming LH near prev_low
        if recent_low < prev_low - 0.3 * cur_atr and recent_high < prev_high:
            if abs(float(highs[i]) - prev_low) <= 0.55 * cur_atr and closes[i] < opens[i]:
                out[i] = "SHORT"
                continue

        # Uptrend continuation: made HH above prev_high, now forming HL near prev_high
        if recent_high > prev_high + 0.3 * cur_atr and recent_low > prev_low:
            if abs(float(lows[i]) - prev_high) <= 0.55 * cur_atr and closes[i] > opens[i]:
                out[i] = "LONG"
    return out


def wedge_compression_supply_demand(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    lookback: int = 32,
) -> list[Direction]:
    """Rising Wedge compression into Supply Zone (SHORT) / Falling Wedge into Demand Zone (LONG)."""
    n = len(closes)
    out: list[Direction] = ["NEUTRAL"] * n
    for i in range(lookback + 4, n):
        cur_atr = max(float(atr[i]), 1e-9)
        supply_hi = float(np.max(highs[i - lookback : i - 8]))
        demand_lo = float(np.min(lows[i - lookback : i - 8]))

        # Compression check: recent 6-bar average range narrower than prior 12-bar range
        early_rng = float(np.mean(highs[i - 18 : i - 6] - lows[i - 18 : i - 6]))
        late_rng = float(np.mean(highs[i - 6 : i] - lows[i - 6 : i]))
        compressed = late_rng < early_rng * 0.92

        if compressed:
            # Rising wedge pullback into Supply + breakdown candle
            rising_lows = float(np.min(lows[i - 4 : i])) > float(np.min(lows[i - 10 : i - 4]))
            if rising_lows and float(highs[i - 1]) >= supply_hi - 0.7 * cur_atr and closes[i] < opens[i] and closes[i] < float(lows[i - 1]):
                out[i] = "SHORT"
                continue

            # Falling wedge pullback into Demand + breakout candle
            falling_highs = float(np.max(highs[i - 4 : i])) < float(np.max(highs[i - 10 : i - 4]))
            if falling_highs and float(lows[i - 1]) <= demand_lo + 0.7 * cur_atr and closes[i] > opens[i] and closes[i] > float(highs[i - 1]):
                out[i] = "LONG"
    return out


def inducement_lq_grab_ifc_entry(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    lookback: int = 24,
) -> list[Direction]:
    """ICT/SMC LQ Grab (X) + Internal BOS + IFC / Inducement Entry (Image 3)."""
    n = len(closes)
    out: list[Direction] = ["NEUTRAL"] * n
    for i in range(lookback + 4, n):
        cur_atr = max(float(atr[i]), 1e-9)
        int_high = float(np.max(highs[i - 10 : i - 1]))
        int_low = float(np.min(lows[i - 10 : i - 1]))
        htf_supply = float(np.max(highs[i - lookback : i - 10]))
        htf_demand = float(np.min(lows[i - lookback : i - 10]))

        # Bearish Inducement Sweep: wick grabs liquidity above internal high near HTF Supply & closes bearish
        if float(highs[i]) > int_high and float(highs[i]) <= htf_supply + 0.5 * cur_atr and closes[i] < int_high and closes[i] < opens[i]:
            out[i] = "SHORT"
            continue

        # Bullish Inducement Sweep: wick grabs liquidity below internal low near HTF Demand & closes bullish
        if float(lows[i]) < int_low and float(lows[i]) >= htf_demand - 0.5 * cur_atr and closes[i] > int_low and closes[i] > opens[i]:
            out[i] = "LONG"
    return out


def evaluate_v18_series(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
) -> list[V18SignalSnapshot]:
    """Evaluate all four V18 causal SMC/Market-Structure strategies across an OHLCV series."""
    rbr = range_breakout_retest(opens, highs, lows, closes, atr)
    ms = market_structure_lh_hl_retest(opens, highs, lows, closes, atr)
    wdg = wedge_compression_supply_demand(opens, highs, lows, closes, atr)
    ind = inducement_lq_grab_ifc_entry(opens, highs, lows, closes, atr)

    snaps: list[V18SignalSnapshot] = []
    for i in range(len(closes)):
        sc = 0.0
        for sig, w in ((rbr[i], 1.25), (ms[i], 1.35), (wdg[i], 1.30), (ind[i], 1.40)):
            if sig == "LONG":
                sc += w
            elif sig == "SHORT":
                sc -= w
        snaps.append(
            V18SignalSnapshot(
                range_break_retest=rbr[i],
                structure_lh_hl_retest=ms[i],
                wedge_supply_demand=wdg[i],
                inducement_ifc_entry=ind[i],
                v18_score=round(sc, 3),
            )
        )
    return snaps
