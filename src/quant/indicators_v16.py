"""V16 Causal Price Action & Volume Profile Confluence Strategies.

Implements the four additional chart playbooks with strict zero look-ahead bias
(every output at index `i` depends strictly on `bars[:i+1]`):
1. Simple Price Action: Double Top (M) / Double Bottom (W) + Neckline Breakout + Retest Entry.
2. SMC Bearish/Bullish Order Block + FVG + BOS Retrace Entry.
3. Volume Profile (VP) High-Node Supply/Demand + Trendline Breakout + Retest.
4. 100 Moving Average + High Volume Profile Area Retest Confluence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

Direction = Literal["LONG", "SHORT", "NEUTRAL"]


@dataclass(frozen=True)
class V16SignalSnapshot:
    """Causal V16 signal evaluation at bar `i`."""

    double_top_bottom_retest: Direction
    ob_fvg_bos_retrace: Direction
    vp_trendline_break_retest: Direction
    ma100_vp_confluence: Direction
    poc_price: float
    ma_100_value: float
    v16_reasons: tuple[str, ...]
    v16_score: float


def _causal_sma(values: np.ndarray, period: int) -> np.ndarray:
    n = len(values)
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    csum = np.cumsum(values, dtype=np.float64)
    for i in range(n):
        start = max(0, i - period + 1)
        total = csum[i] - (csum[start - 1] if start > 0 else 0.0)
        out[i] = float(total / (i - start + 1))
    return out


def _causal_poc_zone(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    i: int,
    lookback: int = 48,
    bins: int = 16,
) -> tuple[float, float, float]:
    """Compute causal Volume Profile Point-of-Control (POC) zone [low, mid, high] on bars[:i+1]."""
    start = max(0, i - lookback + 1)
    lo = float(np.min(lows[start : i + 1]))
    hi = float(np.max(highs[start : i + 1]))
    if hi <= lo + 1e-9:
        c = float(closes[i])
        return c, c, c

    edges = np.linspace(lo, hi, bins + 1)
    hist = np.zeros(bins, dtype=np.float64)
    tp = (highs[start : i + 1] + lows[start : i + 1] + closes[start : i + 1]) / 3.0
    vol = np.where(volumes[start : i + 1] > 0, volumes[start : i + 1], 1.0)
    indices = np.clip(np.floor((tp - lo) / (hi - lo) * bins).astype(int), 0, bins - 1)
    for b_idx, v in zip(indices, vol, strict=False):
        hist[b_idx] += float(v)
    poc_bin = int(np.argmax(hist))
    return float(edges[poc_bin]), float((edges[poc_bin] + edges[poc_bin + 1]) / 2.0), float(edges[poc_bin + 1])


def double_top_bottom_retest(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    lookback: int = 30,
) -> list[Direction]:
    """Double Top (M) / Double Bottom (W) Neckline Breakout + Retest Entry."""
    n = len(closes)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(lookback + 4, n):
        cur_atr = max(float(atr[i]), 1e-9)
        win_h = highs[i - lookback : i - 3]
        win_l = lows[i - lookback : i - 3]
        half = len(win_h) // 2
        if half < 4:
            continue

        # Double Top (M): two comparable peaks with a valley neckline, broken down & retested
        p1 = float(np.max(win_h[:half]))
        p2 = float(np.max(win_h[half:]))
        neckline_short = float(np.min(win_l[half // 2 :]))
        if abs(p1 - p2) <= 0.6 * cur_atr and p1 > neckline_short + 0.8 * cur_atr:
            broke_down = float(np.min(closes[i - 3 : i])) < neckline_short
            retest_short = (
                abs(float(highs[i]) - neckline_short) <= 0.45 * cur_atr
                and closes[i] < opens[i]
                and closes[i] < neckline_short
            )
            if broke_down and retest_short:
                signals[i] = "SHORT"
                continue

        # Double Bottom (W): two comparable troughs with a peak neckline, broken up & retested
        b1 = float(np.min(win_l[:half]))
        b2 = float(np.min(win_l[half:]))
        neckline_long = float(np.max(win_h[half // 2 :]))
        if abs(b1 - b2) <= 0.6 * cur_atr and neckline_long > b1 + 0.8 * cur_atr:
            broke_up = float(np.max(closes[i - 3 : i])) > neckline_long
            retest_long = (
                abs(float(lows[i]) - neckline_long) <= 0.45 * cur_atr
                and closes[i] > opens[i]
                and closes[i] > neckline_long
            )
            if broke_up and retest_long:
                signals[i] = "LONG"
    return signals


def ob_fvg_bos_retrace(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    lookback: int = 24,
) -> list[Direction]:
    """Causal BOS + Fair Value Gap (FVG) + Order Block Retrace Entry."""
    n = len(closes)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(lookback + 4, n):
        cur_atr = max(float(atr[i]), 1e-9)
        prior_low = float(np.min(lows[i - lookback : i - 5]))
        prior_high = float(np.max(highs[i - lookback : i - 5]))

        # Bearish BOS + Bearish FVG + Bearish OB retest
        bearish_bos = float(np.min(closes[i - 5 : i - 1])) < prior_low
        if bearish_bos:
            for k in range(i - 3, max(2, i - 13), -1):
                bearish_fvg = float(highs[k]) < float(lows[k - 2])
                if bearish_fvg and closes[k - 1] > opens[k - 1]:
                    ob_low, ob_high = float(lows[k - 1]), float(highs[k - 1])
                    if highs[i] >= ob_low - 0.15 * cur_atr and lows[i] <= ob_high and closes[i] < opens[i]:
                        signals[i] = "SHORT"
                        break
            if signals[i] != "NEUTRAL":
                continue

        # Bullish BOS + Bullish FVG + Bullish OB retest
        bullish_bos = float(np.max(closes[i - 5 : i - 1])) > prior_high
        if bullish_bos:
            for k in range(i - 3, max(2, i - 13), -1):
                bullish_fvg = float(lows[k]) > float(highs[k - 2])
                if bullish_fvg and closes[k - 1] < opens[k - 1]:
                    ob_low, ob_high = float(lows[k - 1]), float(highs[k - 1])
                    if lows[i] <= ob_high + 0.15 * cur_atr and highs[i] >= ob_low and closes[i] > opens[i]:
                        signals[i] = "LONG"
                        break
    return signals


def evaluate_v16_series(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    atr: np.ndarray,
) -> list[V16SignalSnapshot]:
    """Evaluate all V16 Price Action, Order Block/FVG, Volume Profile, and 100MA signals causally."""
    n = len(closes)
    ma100 = _causal_sma(closes, 100)
    dt_db = double_top_bottom_retest(opens, highs, lows, closes, atr)
    ob_fvg = ob_fvg_bos_retrace(opens, highs, lows, closes, atr)

    snapshots: list[V16SignalSnapshot] = []
    for i in range(n):
        cur_atr = max(float(atr[i]), 1e-9)
        poc_lo, poc_mid, poc_hi = _causal_poc_zone(highs, lows, closes, volumes, i, lookback=48, bins=16)
        vp_sig: Direction = "NEUTRAL"
        ma_vp_sig: Direction = "NEUTRAL"

        if i >= 100:
            # High VP Area + Trendline Breakout + Supply/Demand Retest
            prev_hi = float(np.max(highs[i - 16 : i - 2]))
            prev_lo = float(np.min(lows[i - 16 : i - 2]))
            near_poc = poc_lo - 0.35 * cur_atr <= float(closes[i]) <= poc_hi + 0.35 * cur_atr
            if near_poc and closes[i] > opens[i] and closes[i - 1] > poc_mid and closes[i] > prev_lo + 0.5 * cur_atr:
                vp_sig = "LONG"
            elif near_poc and closes[i] < opens[i] and closes[i - 1] < poc_mid and closes[i] < prev_hi - 0.5 * cur_atr:
                vp_sig = "SHORT"

            # MA 100 + High VP Area Retest Confluence
            near_ma100 = abs(float(lows[i]) - ma100[i]) <= 0.55 * cur_atr or abs(float(highs[i]) - ma100[i]) <= 0.55 * cur_atr
            if near_ma100 and near_poc:
                if closes[i] > ma100[i] and closes[i] > opens[i]:
                    ma_vp_sig = "LONG"
                elif closes[i] < ma100[i] and closes[i] < opens[i]:
                    ma_vp_sig = "SHORT"

        reasons: list[str] = []
        score = 0.0
        for name, sig, w in (
            ("DOUBLE_TOP_BOTTOM_RETEST", dt_db[i], 1.3),
            ("OB_FVG_BOS_RETRACE", ob_fvg[i], 1.45),
            ("VP_HIGH_NODE_RETEST", vp_sig, 1.25),
            ("MA100_VP_CONFLUENCE", ma_vp_sig, 1.4),
        ):
            if sig == "LONG":
                score += w
                reasons.append(f"{name}:LONG")
            elif sig == "SHORT":
                score -= w
                reasons.append(f"{name}:SHORT")

        snapshots.append(
            V16SignalSnapshot(
                double_top_bottom_retest=dt_db[i],
                ob_fvg_bos_retrace=ob_fvg[i],
                vp_trendline_break_retest=vp_sig,
                ma100_vp_confluence=ma_vp_sig,
                poc_price=round(poc_mid, 2),
                ma_100_value=round(float(ma100[i]), 2),
                v16_reasons=tuple(reasons),
                v16_score=round(score, 3),
            )
        )
    return snapshots
